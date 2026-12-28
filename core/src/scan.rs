//! 扫描文件夹并判定重复（内容哈希 + 文件名相似）。

use crate::human::human_size;
use crate::name::{name_template, normalize_name, splitext};
use crate::similarity::ratio;
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::collections::{HashMap, HashSet};
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant, UNIX_EPOCH};

/// 归一化后同名（或同一连号模板）的文件超过这个数，就当作系列文件/同类资源，不做名称匹配
pub const SERIES_LIMIT: usize = 8;
/// 同目录同扩展名的文件超过这个数时跳过模糊匹配，避免 O(n^2) 拖慢扫描
pub const FUZZY_BUCKET_LIMIT: usize = 400;
/// 粗筛时只读文件开头这么多字节
pub const PARTIAL_BYTES: u64 = 64 * 1024;
/// 递归扫描时永远不进入的系统目录
const EXCLUDE_DIRS: [&str; 2] = ["$recycle.bin", "system volume information"];

const FILE_HIDDEN: u32 = 0x2;
const FILE_SYSTEM: u32 = 0x4;
const FILE_OFFLINE: u32 = 0x1000;
const FILE_RECALL_ON_OPEN: u32 = 0x40000;
const FILE_RECALL_ON_DATA_ACCESS: u32 = 0x400000;
/// 仅在线的云盘文件（OneDrive「按需文件」等）：一读就会触发下载，所以不比对内容
const FILE_CLOUD_ONLY: u32 = FILE_OFFLINE | FILE_RECALL_ON_OPEN | FILE_RECALL_ON_DATA_ACCESS;

const HASH_CHUNK: usize = 1024 * 1024;

/// 扫描阶段。序列化后与旧版 Python 的 stage 名称一致。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Stage {
    Collect,
    Hash,
    Verify,
    Name,
    Done,
}

/// 一条进度事件。
#[derive(Debug, Clone, Serialize)]
pub struct Progress {
    pub stage: Stage,
    pub done: u64,
    pub total: u64,
    pub current: String,
}

/// 一个被扫描到的文件。
#[derive(Debug, Clone, Serialize)]
pub struct FileRecord {
    pub path: String,
    pub name: String,
    pub size: u64,
    /// 修改时间（Unix 秒，含小数）
    pub mtime: f64,
    pub hash: Option<String>,
    pub norm: String,
    pub tmpl: String,
    pub ext: String,
    pub series: bool,
    pub cloud: bool,
}

/// 一组重复文件。
#[derive(Debug, Clone, Serialize)]
pub struct Group {
    /// "hash"（内容相同）或 "name"（名称相似）
    pub reason: String,
    pub detail: String,
    pub files: Vec<FileRecord>,
    /// 可释放（或最多可释放）的字节数
    pub waste: u64,
}

/// 扫描结果。
#[derive(Debug, Clone, Serialize)]
pub struct ScanResult {
    pub groups: Vec<Group>,
    pub total_files: usize,
    pub unreadable: usize,
    pub cloud_only: usize,
}

/// 扫描失败的原因。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ScanError {
    /// 文件夹不存在或无法访问（附可直接展示给用户的文字）
    InvalidFolder(String),
    /// 用户取消了扫描
    Cancelled,
}

impl std::fmt::Display for ScanError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            ScanError::InvalidFolder(msg) => write!(f, "{msg}"),
            ScanError::Cancelled => write!(f, "已取消"),
        }
    }
}

impl std::error::Error for ScanError {}

/// 扫描参数。
#[derive(Debug, Clone)]
pub struct ScanOptions {
    pub folder: PathBuf,
    pub recursive: bool,
    pub check_hash: bool,
    pub check_name: bool,
    /// 文件名相似度阈值 0.0 ~ 1.0
    pub threshold: f64,
    /// 忽略小于该字节数的文件
    pub min_size: u64,
    /// 跳过隐藏/系统属性的文件和目录
    pub skip_system: bool,
}

impl ScanOptions {
    /// 以旧版 Python 的默认值构造参数。
    pub fn new(folder: impl Into<PathBuf>) -> Self {
        ScanOptions {
            folder: folder.into(),
            recursive: false,
            check_hash: true,
            check_name: true,
            threshold: 0.8,
            min_size: 0,
            skip_system: false,
        }
    }
}

fn now_unix_f64(t: std::time::SystemTime) -> f64 {
    match t.duration_since(UNIX_EPOCH) {
        Ok(d) => d.as_secs_f64(),
        Err(e) => -e.duration().as_secs_f64(),
    }
}

fn path_len(path: &str) -> usize {
    path.chars().count()
}

/// 组内文件排序：修改时间早的在前，其次路径短的、再按路径字典序。
fn cmp_records(a: &FileRecord, b: &FileRecord) -> std::cmp::Ordering {
    a.mtime
        .total_cmp(&b.mtime)
        .then_with(|| path_len(&a.path).cmp(&path_len(&b.path)))
        .then_with(|| a.path.cmp(&b.path))
}

fn is_cloud(attrs: u32) -> bool {
    attrs & FILE_CLOUD_ONLY != 0
}

fn hidden_or_system(attrs: u32) -> bool {
    attrs & (FILE_HIDDEN | FILE_SYSTEM) != 0
}

/// 收集目录下的文件（与旧版 `_walk_files` 相同的遍历规则：不跟随链接/联接、
/// 跳过回收站等系统目录、读不了的条目直接跳过）。每找到一个文件回调一次。
fn walk_files(
    top: &Path,
    recursive: bool,
    skip_system: bool,
    on_file: &mut dyn FnMut(PathBuf, &fs::Metadata) -> Result<(), ScanError>,
) -> Result<(), ScanError> {
    let it = match fs::read_dir(top) {
        Ok(it) => it,
        Err(_) => return Ok(()),
    };
    for entry in it {
        let entry = match entry {
            Ok(e) => e,
            Err(_) => continue,
        };
        let ft = match entry.file_type() {
            Ok(ft) => ft,
            Err(_) => continue,
        };
        // 在 Windows 上 is_symlink() 同时覆盖符号链接和目录联接（junction）
        if ft.is_symlink() {
            continue;
        }
        let path = entry.path();
        if ft.is_dir() {
            if !recursive {
                continue;
            }
            let name_lower = entry.file_name().to_string_lossy().to_lowercase();
            if EXCLUDE_DIRS.contains(&name_lower.as_str()) {
                continue;
            }
            let md = match fs::symlink_metadata(&path) {
                Ok(m) => m,
                Err(_) => continue,
            };
            if skip_system && hidden_or_system(file_attributes(&md)) {
                continue;
            }
            walk_files(&path, recursive, skip_system, on_file)?;
            continue;
        }
        if !ft.is_file() {
            continue;
        }
        // DirEntry::metadata 不跟随链接，且 Windows 上直接用目录枚举时拿到的数据，不额外产生系统调用
        let md = match entry.metadata() {
            Ok(m) => m,
            Err(_) => continue,
        };
        on_file(path, &md)?;
    }
    Ok(())
}

#[cfg(windows)]
fn file_attributes(md: &fs::Metadata) -> u32 {
    use std::os::windows::fs::MetadataExt;
    md.file_attributes()
}

#[cfg(not(windows))]
fn file_attributes(_md: &fs::Metadata) -> u32 {
    0
}

#[cfg(windows)]
fn file_size(md: &fs::Metadata) -> u64 {
    use std::os::windows::fs::MetadataExt;
    md.file_size()
}

#[cfg(not(windows))]
fn file_size(md: &fs::Metadata) -> u64 {
    md.len()
}

/// 进度与取消的辅助状态。
struct Ticker<'a> {
    progress: &'a mut dyn FnMut(&Progress),
    cancel: &'a dyn Fn() -> bool,
    stage: Stage,
    done: u64,
    total: u64,
    current: String,
    last: Instant,
}

impl<'a> Ticker<'a> {
    fn new(progress: &'a mut dyn FnMut(&Progress), cancel: &'a dyn Fn() -> bool) -> Self {
        Ticker {
            progress,
            cancel,
            stage: Stage::Collect,
            done: 0,
            total: 0,
            current: String::new(),
            last: Instant::now(),
        }
    }

    fn check_cancel(&self) -> Result<(), ScanError> {
        if (self.cancel)() {
            Err(ScanError::Cancelled)
        } else {
            Ok(())
        }
    }

    fn emit(&mut self) {
        (self.progress)(&Progress {
            stage: self.stage,
            done: self.done,
            total: self.total,
            current: self.current.clone(),
        });
    }

    fn set_stage(&mut self, stage: Stage, total: u64) {
        self.stage = stage;
        self.total = total;
        self.done = 0;
        // 让第一块数据到来时立刻报一次进度（旧版 tick 初始为 0，第一块必报）
        self.last = Instant::now()
            .checked_sub(Duration::from_millis(60))
            .unwrap_or_else(Instant::now);
    }

    /// 每读入一块数据回调一次：累计字节数、检查取消、限流上报进度。
    fn chunk(&mut self, nbytes: u64) -> Result<(), ScanError> {
        self.done += nbytes;
        self.check_cancel()?;
        if self.last.elapsed() >= Duration::from_millis(50) {
            self.last = Instant::now();
            self.emit();
        }
        Ok(())
    }
}

enum HashErr {
    Io,
    Cancelled,
}

/// 分块计算文件哈希，避免大文件占满内存。
///
/// `limit` 为 `Some(n)` 时最多读入 n 字节（粗筛用）。
/// `on_chunk` 每读完一块回调一次，可用来报进度/请求取消。
fn compute_hash(
    path: &Path,
    limit: Option<u64>,
    on_chunk: &mut dyn FnMut(u64) -> Result<(), ScanError>,
) -> Result<String, HashErr> {
    let mut f = fs::File::open(path).map_err(|_| HashErr::Io)?;
    let mut hasher = Sha256::new();
    let mut remaining = limit;
    let mut buf = vec![0u8; HASH_CHUNK];
    loop {
        let want = match remaining {
            Some(r) => r.min(HASH_CHUNK as u64) as usize,
            None => HASH_CHUNK,
        };
        if want == 0 {
            break;
        }
        let n = match f.read(&mut buf[..want]) {
            Ok(n) => n,
            Err(_) => return Err(HashErr::Io),
        };
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
        match on_chunk(n as u64) {
            Ok(()) => {}
            Err(_) => return Err(HashErr::Cancelled),
        }
        if let Some(r) = remaining.as_mut() {
            *r -= n as u64;
            if *r == 0 {
                break;
            }
        }
    }
    let digest = hasher.finalize();
    let mut hex = String::with_capacity(digest.len() * 2);
    for b in digest {
        hex.push_str(&format!("{b:02x}"));
    }
    Ok(hex)
}

/// 给记录打上 series 标记：同名的太多，或属于一个很大的连号模板。
fn mark_series(records: &mut [FileRecord], usable: &[usize]) {
    let mut by_norm: HashMap<(String, String), usize> = HashMap::new();
    let mut by_tmpl: HashMap<(String, String), usize> = HashMap::new();
    for &i in usable {
        let r = &records[i];
        *by_norm.entry((r.norm.clone(), r.ext.clone())).or_insert(0) += 1;
        if r.tmpl.contains('#') {
            *by_tmpl.entry((r.tmpl.clone(), r.ext.clone())).or_insert(0) += 1;
        }
    }
    for &i in usable {
        let r = &mut records[i];
        let n = by_norm
            .get(&(r.norm.clone(), r.ext.clone()))
            .copied()
            .unwrap_or(0);
        let t = by_tmpl
            .get(&(r.tmpl.clone(), r.ext.clone()))
            .copied()
            .unwrap_or(0);
        r.series = n > SERIES_LIMIT || t > SERIES_LIMIT;
    }
}

fn uf_find(parent: &mut [usize], mut x: usize) -> usize {
    while parent[x] != x {
        parent[x] = parent[parent[x]];
        x = parent[x];
    }
    x
}

fn uf_union(parent: &mut [usize], a: usize, b: usize) {
    let ra = uf_find(parent, a);
    let rb = uf_find(parent, b);
    if ra != rb {
        parent[ra] = rb;
    }
}

fn dir_key(path: &str) -> String {
    Path::new(path)
        .parent()
        .map(|p| p.to_string_lossy().into_owned())
        .unwrap_or_default()
}

/// 用并查集把「文件名相同/相似」的记录聚成簇。返回簇列表（每簇是 `usable` 的下标列表）。
///
/// `usable` 里的记录需要是归一化名非空、且不属于连号系列的文件。
fn cluster_by_name(records: &[FileRecord], usable: &[usize], threshold: f64) -> Vec<Vec<usize>> {
    let n = usable.len();
    let mut parent: Vec<usize> = (0..n).collect();

    // 1) 归一化后完全相同的直接归为一簇（限同扩展名）
    let mut by_norm: HashMap<(&str, &str), Vec<usize>> = HashMap::new();
    for (i, &ri) in usable.iter().enumerate() {
        let r = &records[ri];
        by_norm
            .entry((r.norm.as_str(), r.ext.as_str()))
            .or_default()
            .push(i);
    }
    for idxs in by_norm.values() {
        for &k in &idxs[1..] {
            uf_union(&mut parent, idxs[0], k);
        }
    }

    // 2) 同目录 + 同扩展名内做模糊匹配（限制规模，避免全量 O(n^2) 爆炸）
    let mut by_de: HashMap<(String, &str), Vec<usize>> = HashMap::new();
    for (i, &ri) in usable.iter().enumerate() {
        let r = &records[ri];
        by_de
            .entry((dir_key(&r.path), r.ext.as_str()))
            .or_default()
            .push(i);
    }
    for idxs in by_de.values() {
        let m = idxs.len();
        if m < 2 || m > FUZZY_BUCKET_LIMIT {
            continue;
        }
        for i in 0..m {
            let a = &records[usable[idxs[i]]];
            for j in (i + 1)..m {
                let b = &records[usable[idxs[j]]];
                if a.tmpl == b.tmpl {
                    // 只差一串数字：IMG_0001 / IMG_0002、2024-01-01 / 2024-01-02
                    // 是编号相邻的不同文件，不是重复
                    continue;
                }
                // 剪枝：ratio() 的数学上界是 2*min/(la+lb)，上界都够不到阈值就不必算
                let la = path_len(&a.norm);
                let lb = path_len(&b.norm);
                if 2.0 * la.min(lb) as f64 / ((la + lb) as f64) < threshold {
                    continue;
                }
                if ratio(&a.norm, &b.norm) >= threshold {
                    uf_union(&mut parent, idxs[i], idxs[j]);
                }
            }
        }
    }

    // 按「首次出现的下标」顺序收集各簇（与旧版字典的插入顺序一致）
    let mut order: Vec<usize> = Vec::new();
    let mut clusters: HashMap<usize, Vec<usize>> = HashMap::new();
    for i in 0..n {
        let root = uf_find(&mut parent, i);
        if !clusters.contains_key(&root) {
            order.push(root);
        }
        clusters.entry(root).or_default().push(i);
    }
    order
        .into_iter()
        .filter_map(|root| clusters.remove(&root))
        .filter(|c| c.len() > 1)
        .map(|mut c| {
            c.sort_unstable();
            c
        })
        .collect()
}

/// 扫描文件夹并返回重复分组。
///
/// `progress` 会收到各阶段的进度（collect / hash / verify / name / done）；
/// `cancel` 返回 true 时尽快中止并返回 [`ScanError::Cancelled`]。
pub fn scan_folder(
    opts: &ScanOptions,
    progress: &mut dyn FnMut(&Progress),
    cancel: &dyn Fn() -> bool,
) -> Result<ScanResult, ScanError> {
    if !opts.folder.is_dir() {
        return Err(ScanError::InvalidFolder(format!(
            "文件夹不存在或无法访问：\n{}",
            opts.folder.display()
        )));
    }
    // 结果里一律用绝对路径
    let folder = std::path::absolute(&opts.folder).unwrap_or_else(|_| opts.folder.clone());

    let mut ticker = Ticker::new(progress, cancel);

    // ---- 阶段 1: 收集文件 ----
    ticker.stage = Stage::Collect;
    ticker.done = 0;
    ticker.total = 0;
    ticker.current = folder.to_string_lossy().into_owned();
    ticker.emit();

    let mut records: Vec<FileRecord> = Vec::new();
    let mut unreadable: usize = 0;
    let mut cloud_only: usize = 0;

    {
        let mut on_file = |path: PathBuf, md: &fs::Metadata| -> Result<(), ScanError> {
            ticker.check_cancel()?;
            let attrs = file_attributes(md);
            if opts.skip_system && hidden_or_system(attrs) {
                return Ok(());
            }
            let size = file_size(md);
            if size < opts.min_size {
                return Ok(());
            }
            let cloud = is_cloud(attrs);
            if cloud {
                cloud_only += 1;
            }
            let path_str = path.to_string_lossy().into_owned();
            let name = path
                .file_name()
                .map(|n| n.to_string_lossy().into_owned())
                .unwrap_or_default();
            let norm = normalize_name(&name);
            let tmpl = name_template(&name);
            let ext = splitext(&name).1.to_lowercase();
            let mtime = md.modified().map(now_unix_f64).unwrap_or(0.0);
            records.push(FileRecord {
                path: path_str.clone(),
                name,
                size,
                mtime,
                hash: None,
                norm,
                tmpl,
                ext,
                series: false,
                cloud,
            });
            ticker.done = records.len() as u64;
            ticker.current = path_str;
            ticker.emit();
            Ok(())
        };
        walk_files(&folder, opts.recursive, opts.skip_system, &mut on_file)?;
    }

    let total = records.len();
    let mut groups: Vec<Group> = Vec::new();
    // 记录下标 -> 所在哈希组的下标
    let mut hash_group_of: HashMap<usize, usize> = HashMap::new();

    // ---- 阶段 2: 内容判重（仅对大小相同的文件计算哈希）----
    if opts.check_hash && total > 1 {
        let mut size_order: Vec<u64> = Vec::new();
        let mut by_size: HashMap<u64, Vec<usize>> = HashMap::new();
        for (i, r) in records.iter().enumerate() {
            if !by_size.contains_key(&r.size) {
                size_order.push(r.size);
            }
            by_size.entry(r.size).or_default().push(i);
        }
        // 0 字节文件全部"内容相同"但删了不省空间，只会产生噪音分组，跳过
        let mut candidates: Vec<usize> = Vec::new();
        for size in &size_order {
            let rs = &by_size[size];
            if rs.len() > 1 && records[rs[0]].size > 0 {
                for &i in rs {
                    if !records[i].cloud {
                        candidates.push(i);
                    }
                }
            }
        }

        let hash_total: u64 = candidates
            .iter()
            .map(|&i| records[i].size.min(PARTIAL_BYTES))
            .sum();
        ticker.set_stage(Stage::Hash, hash_total);
        ticker.emit();

        // 粗筛：先只读开头。大小相同但开头就不一样的文件，没必要整份读完
        let mut partial_order: Vec<(u64, String)> = Vec::new();
        let mut by_partial: HashMap<(u64, String), Vec<usize>> = HashMap::new();
        for &ci in &candidates {
            ticker.check_cancel()?;
            ticker.current = records[ci].path.clone();
            let whole = records[ci].size <= PARTIAL_BYTES;
            let limit = if whole { None } else { Some(PARTIAL_BYTES) };
            let path = PathBuf::from(&records[ci].path);
            let outcome = {
                let tick = &mut ticker;
                compute_hash(&path, limit, &mut |n| tick.chunk(n))
            };
            match outcome {
                Ok(digest) => {
                    if whole {
                        records[ci].hash = Some(digest); // 小文件读完开头就是读完了
                    } else {
                        let key = (records[ci].size, digest);
                        if !by_partial.contains_key(&key) {
                            partial_order.push(key.clone());
                        }
                        by_partial.entry(key).or_default().push(ci);
                    }
                }
                Err(HashErr::Io) => {
                    unreadable += 1;
                }
                Err(HashErr::Cancelled) => return Err(ScanError::Cancelled),
            }
            ticker.emit();
        }

        // 精读：开头一致的才读完整文件。分母只算这些文件，进度条才能走到 100%
        let mut pending: Vec<usize> = Vec::new();
        for key in &partial_order {
            let rs = &by_partial[key];
            if rs.len() > 1 {
                pending.extend_from_slice(rs);
            }
        }
        let verify_total: u64 = pending.iter().map(|&i| records[i].size).sum();
        ticker.set_stage(Stage::Verify, verify_total);
        if !pending.is_empty() {
            ticker.emit();
        }
        for &pi in &pending {
            ticker.check_cancel()?;
            ticker.current = records[pi].path.clone();
            let path = PathBuf::from(&records[pi].path);
            let outcome = {
                let tick = &mut ticker;
                compute_hash(&path, None, &mut |n| tick.chunk(n))
            };
            match outcome {
                Ok(digest) => records[pi].hash = Some(digest),
                Err(HashErr::Io) => {
                    unreadable += 1;
                }
                Err(HashErr::Cancelled) => return Err(ScanError::Cancelled),
            }
            ticker.emit();
        }

        let mut hash_order: Vec<String> = Vec::new();
        let mut by_hash: HashMap<String, Vec<usize>> = HashMap::new();
        for &ci in &candidates {
            if let Some(h) = &records[ci].hash {
                if !by_hash.contains_key(h) {
                    hash_order.push(h.clone());
                }
                by_hash.entry(h.clone()).or_default().push(ci);
            }
        }
        for h in &hash_order {
            let rs = &by_hash[h];
            if rs.len() > 1 {
                let mut rs = rs.clone();
                rs.sort_by(|&a, &b| cmp_records(&records[a], &records[b]));
                let waste = records[rs[0]].size * (rs.len() as u64 - 1);
                let gi = groups.len();
                for &i in &rs {
                    hash_group_of.insert(i, gi);
                }
                groups.push(Group {
                    reason: "hash".to_string(),
                    detail: format!("内容完全相同（SHA-256 一致）· 可释放 {}", human_size(waste)),
                    files: rs.iter().map(|&i| records[i].clone()).collect(),
                    waste,
                });
            }
        }
    }

    // ---- 阶段 3: 文件名判重 ----
    if opts.check_name && total > 1 {
        ticker.set_stage(Stage::Name, total as u64);
        ticker.emit();
        ticker.check_cancel()?;

        let mut usable: Vec<usize> = (0..records.len())
            .filter(|&i| !records[i].norm.is_empty())
            .collect();
        mark_series(&mut records, &usable);
        usable.retain(|&i| !records[i].series);
        let clusters = cluster_by_name(&records, &usable, opts.threshold);
        for c in clusters {
            ticker.check_cancel()?;
            let mut files: Vec<usize> = c.iter().map(|&k| usable[k]).collect();
            // 整簇都已列在同一个哈希组里的话，不再重复列出
            let owners: HashSet<i64> = files
                .iter()
                .map(|&fi| hash_group_of.get(&fi).map(|&g| g as i64).unwrap_or(-1))
                .collect();
            if owners.len() == 1 && !owners.contains(&-1) {
                continue;
            }
            files.sort_by(|&a, &b| cmp_records(&records[a], &records[b]));
            let waste: u64 = files[1..].iter().map(|&i| records[i].size).sum();
            groups.push(Group {
                reason: "name".to_string(),
                detail: format!(
                    "文件名高度相似（≥ {:.0}%）· 内容未必相同",
                    opts.threshold * 100.0
                ),
                files: files.iter().map(|&i| records[i].clone()).collect(),
                waste,
            });
        }
        ticker.done = total as u64;
        ticker.emit();
    }

    // 哈希组排在前面（更可靠），组内按可释放空间降序（稳定排序）
    groups.sort_by(|a, b| {
        let ra = if a.reason == "hash" { 0 } else { 1 };
        let rb = if b.reason == "hash" { 0 } else { 1 };
        ra.cmp(&rb).then_with(|| b.waste.cmp(&a.waste))
    });

    ticker.stage = Stage::Done;
    ticker.done = total as u64;
    ticker.total = total as u64;
    ticker.current.clear();
    ticker.emit();

    Ok(ScanResult {
        groups,
        total_files: total,
        unreadable,
        cloud_only,
    })
}
