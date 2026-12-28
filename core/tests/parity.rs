//! 核心逻辑的回归测试 —— 逐条移植自旧版 `test_dupcore.py`。
//!
//! 运行: `cargo test`（在 core/ 目录下）

use dupchecker_core::{
    delete_files, name_template, normalize_name, scan_folder, ScanError, ScanOptions, ScanResult,
    Stage, PARTIAL_BYTES,
};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, Instant, UNIX_EPOCH};

static COUNTER: AtomicUsize = AtomicUsize::new(0);

struct TempDir {
    path: PathBuf,
}

impl TempDir {
    fn new() -> Self {
        let path = std::env::temp_dir().join(format!(
            "dupchecker-test-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::SeqCst)
        ));
        let _ = fs::remove_dir_all(&path);
        fs::create_dir_all(&path).unwrap();
        TempDir { path }
    }
    fn path(&self) -> &Path {
        &self.path
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.path);
    }
}

fn write(root: &Path, rel: &str, data: &[u8]) -> PathBuf {
    let path = root.join(rel.replace('/', "\\"));
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).unwrap();
    }
    fs::write(&path, data).unwrap();
    path
}

fn names(group: &dupchecker_core::Group) -> Vec<String> {
    let mut v: Vec<String> = group
        .files
        .iter()
        .map(|f| {
            Path::new(&f.path)
                .file_name()
                .unwrap()
                .to_string_lossy()
                .into_owned()
        })
        .collect();
    v.sort();
    v
}

fn scan_with(root: &Path, configure: impl FnOnce(&mut ScanOptions)) -> ScanResult {
    let mut opts = ScanOptions::new(root);
    opts.recursive = true;
    configure(&mut opts);
    scan_folder(&opts, &mut |_| {}, &|| false).expect("scan failed")
}

fn scan(root: &Path) -> ScanResult {
    scan_with(root, |_| {})
}

fn name_groups_with(root: &Path, configure: impl FnOnce(&mut ScanOptions)) -> Vec<Vec<String>> {
    let res = scan_with(root, |o| {
        o.check_hash = false;
        configure(o);
    });
    res.groups.iter().map(names).collect()
}

fn name_groups(root: &Path) -> Vec<Vec<String>> {
    name_groups_with(root, |_| {})
}

// ---------------------------------------------------------------- 归一化

#[test]
fn test_copy_markers() {
    for variant in [
        "photo(1)",
        "photo （2）",
        "photo - 副本",
        "photo - 副本 (3)",
        "photo_copy",
        "photo - Copy",
        "photo_复制",
        "Copy of photo",
        "Copy (2) of photo",
    ] {
        assert_eq!(
            normalize_name(&format!("{variant}.jpg")),
            "photo",
            "{variant}"
        );
    }
}

#[test]
fn test_version_markers() {
    for variant in ["方案", "方案_v2", "方案-final", "方案_final", "方案 new", "方案 v10 最终"] {
        assert_eq!(
            normalize_name(&format!("{variant}.docx")),
            "方案",
            "{variant}"
        );
    }
}

#[test]
fn test_bare_numbers_are_kept() {
    assert_eq!(normalize_name("IMG_0001.jpg"), "img0001");
    assert_eq!(normalize_name("track-01.mp3"), "track01");
    assert_eq!(normalize_name("app-2024-01-05.log"), "app20240105");
}

#[test]
fn test_words_inside_other_words_are_kept() {
    assert_eq!(normalize_name("copyright.pdf"), "copyright");
    assert_eq!(normalize_name("newest.pdf"), "newest");
    assert_eq!(normalize_name("final exam.pdf"), "finalexam");
    assert_eq!(normalize_name("副本管理办法.docx"), "副本管理办法");
}

#[test]
fn test_separators_ignored() {
    assert_eq!(normalize_name("My File-name.txt"), "myfilename");
}

#[test]
fn test_template() {
    assert_eq!(name_template("IMG_0001.jpg"), "img#");
    assert_eq!(name_template("IMG-0002.JPG"), "img#");
    assert_eq!(name_template("photo.jpg"), "photo");
}

// ---------------------------------------------------------------- 哈希组

#[test]
fn test_identical_content_found_across_folders() {
    let tmp = TempDir::new();
    let root = tmp.path();
    let blob: Vec<u8> = (0..=255u8).cycle().take(256 * 40).collect();
    write(root, "a/data.bin", &blob);
    write(root, "b/deep/copy_of_data.bin", &blob);
    let mut other = blob.clone();
    let n = other.len();
    other[n - 1] = 0;
    write(root, "c/other.bin", &other);

    let res = scan(root);
    let groups = &res.groups;
    assert_eq!(groups.len(), 1);
    assert_eq!(names(&groups[0]), vec!["copy_of_data.bin", "data.bin"]);
    assert_eq!(groups[0].reason, "hash");
    assert_eq!(groups[0].waste, blob.len() as u64);
}

#[test]
fn test_same_size_different_content_not_grouped_even_with_same_head() {
    let tmp = TempDir::new();
    let root = tmp.path();
    let mut head = Vec::new();
    for _ in 0..300 {
        head.extend(0..=255u8);
    }
    let mut a = head.clone();
    a.extend_from_slice(b"AAAA");
    let mut b = head.clone();
    b.extend_from_slice(b"BBBB");
    let c = a.clone();
    write(root, "a/big.bin", &a);
    write(root, "b/big.bin", &b);
    write(root, "c/big.bin", &c);

    let res = scan_with(root, |o| o.check_name = false);
    let groups = &res.groups;
    assert_eq!(groups.len(), 1);
    assert_eq!(names(&groups[0]), vec!["big.bin", "big.bin"]);
    let mut dirs: Vec<String> = groups[0]
        .files
        .iter()
        .map(|f| {
            Path::new(&f.path)
                .parent()
                .unwrap()
                .to_string_lossy()
                .into_owned()
        })
        .collect();
    dirs.sort();
    let mut expected = vec![
        root.join("a").to_string_lossy().into_owned(),
        root.join("c").to_string_lossy().into_owned(),
    ];
    expected.sort();
    assert_eq!(dirs, expected);
}

#[test]
fn test_small_files_and_zero_bytes() {
    let tmp = TempDir::new();
    let root = tmp.path();
    write(root, "a/empty.txt", b"");
    write(root, "b/empty.txt", b"");
    write(root, "a/tiny.txt", b"ab");
    write(root, "b/tiny.txt", b"ab");
    let res = scan_with(root, |o| o.check_name = false);
    assert_eq!(res.groups.len(), 1);
    assert_eq!(names(&res.groups[0]), vec!["tiny.txt", "tiny.txt"]);
}

#[test]
fn test_min_size() {
    let tmp = TempDir::new();
    let root = tmp.path();
    write(root, "a/small.bin", b"12345");
    write(root, "b/small.bin", b"12345");
    let res = scan_with(root, |o| {
        o.check_name = false;
        o.min_size = 10;
    });
    assert!(res.groups.is_empty());
    assert_eq!(res.total_files, 0);
}

#[test]
fn test_keeper_is_oldest() {
    let tmp = TempDir::new();
    let root = tmp.path();
    let blob = b"same content";
    let old = write(root, "z/old.bin", blob);
    let new = write(root, "a/new.bin", blob);
    set_mtime(&old, 1_000_000);
    set_mtime(&new, 2_000_000);
    let res = scan_with(root, |o| o.check_name = false);
    assert_eq!(res.groups[0].files[0].path, old.to_string_lossy());
}

fn set_mtime(path: &Path, secs: u64) {
    let f = fs::OpenOptions::new().write(true).open(path).unwrap();
    f.set_modified(UNIX_EPOCH + Duration::from_secs(secs)).unwrap();
}

#[test]
fn test_unreadable_file_skipped() {
    use std::os::windows::fs::OpenOptionsExt;
    let tmp = TempDir::new();
    let root = tmp.path();
    write(root, "a/locked.bin", b"1234567890");
    write(root, "b/locked.bin", b"1234567890");
    // 独占打开其中一个，模拟「文件被占用」
    let path = root.join("b").join("locked.bin");
    let _handle = fs::OpenOptions::new()
        .read(true)
        .share_mode(0)
        .open(&path)
        .unwrap();
    let res = scan_with(root, |o| o.check_name = false);
    assert!(res.groups.is_empty());
    assert_eq!(res.unreadable, 1);
}

// ---------------------------------------------------------------- 名称组

struct Fixture {
    tmp: TempDir,
    n: usize,
}

impl Fixture {
    fn new() -> Self {
        Fixture {
            tmp: TempDir::new(),
            n: 0,
        }
    }
    fn root(&self) -> &Path {
        self.tmp.path()
    }
    /// 每个文件内容都不同：这里只测文件名判定。
    fn put(&mut self, rel: &str) -> PathBuf {
        self.n += 1;
        let content = format!("content {} ", self.n).repeat(5 + self.n);
        write(self.root(), rel, content.as_bytes())
    }
}

#[test]
fn test_copies_with_markers() {
    let mut fx = Fixture::new();
    for rel in ["photo.jpg", "照片/photo(1).jpg", "备份/photo - 副本.jpg", "x/photo (2).jpg"] {
        fx.put(rel);
    }
    assert_eq!(
        name_groups(fx.root()),
        vec![vec![
            "photo (2).jpg",
            "photo - 副本.jpg",
            "photo(1).jpg",
            "photo.jpg"
        ]]
    );
}

#[test]
fn test_copy_marker_after_number() {
    let mut fx = Fixture::new();
    for rel in ["scan.pdf", "scan - 副本 (3).pdf", "scan(2).pdf", "scan copy.pdf"] {
        fx.put(rel);
    }
    assert_eq!(
        name_groups(fx.root()),
        vec![vec![
            "scan - 副本 (3).pdf",
            "scan copy.pdf",
            "scan(2).pdf",
            "scan.pdf"
        ]]
    );
}

#[test]
fn test_versions_of_a_document() {
    let mut fx = Fixture::new();
    for rel in ["方案.docx", "方案_v2.docx", "方案_final.docx", "方案_new.docx"] {
        fx.put(rel);
    }
    assert_eq!(
        name_groups(fx.root()),
        vec![vec!["方案.docx", "方案_final.docx", "方案_new.docx", "方案_v2.docx"]]
    );
}

#[test]
fn test_camera_numbering_is_not_a_duplicate() {
    let mut fx = Fixture::new();
    for i in 1..=12 {
        fx.put(&format!("IMG_{i:04}.jpg"));
    }
    assert!(name_groups(fx.root()).is_empty());
}

#[test]
fn test_counter_reset_in_another_folder() {
    let mut fx = Fixture::new();
    for i in 1..=5 {
        fx.put(&format!("2023/IMG_{i:04}.jpg"));
        fx.put(&format!("2024/IMG_{i:04}.jpg"));
    }
    assert!(name_groups(fx.root()).is_empty());
}

#[test]
fn test_copy_of_a_numbered_file_still_found() {
    let mut fx = Fixture::new();
    for i in 1..=4 {
        fx.put(&format!("IMG_{i:04}.jpg"));
    }
    fx.put("IMG_0003 - 副本.jpg");
    assert_eq!(
        name_groups(fx.root()),
        vec![vec!["IMG_0003 - 副本.jpg", "IMG_0003.jpg"]]
    );
}

#[test]
fn test_tracks_and_dated_logs() {
    let mut fx = Fixture::new();
    for i in 1..=6 {
        fx.put(&format!("track-{i:02}.mp3"));
        fx.put(&format!("logs/app-2024-01-{i:02}.log"));
        fx.put(&format!("shots/截图 2024-01-{i:02} 1015{i:02}.png"));
    }
    assert!(name_groups(fx.root()).is_empty());
}

#[test]
fn test_different_extensions_are_never_compared() {
    let mut fx = Fixture::new();
    for i in [501, 502] {
        fx.put(&format!("IMG_{i:04}.CR2"));
        fx.put(&format!("IMG_{i:04}.JPG"));
    }
    fx.put("报告.docx");
    fx.put("报告.pdf");
    assert!(name_groups(fx.root()).is_empty());
}

#[test]
fn test_gallery_download_with_parenthesised_numbers() {
    let mut fx = Fixture::new();
    for i in 1..=30 {
        fx.put(&format!("image ({i}).jpg"));
    }
    fx.put("image.jpg");
    assert!(name_groups(fx.root()).is_empty());
}

#[test]
fn test_same_name_in_many_folders_is_not_reported() {
    let mut fx = Fixture::new();
    for i in 0..12 {
        fx.put(&format!("proj{i:02}/config.json"));
    }
    assert!(name_groups(fx.root()).is_empty());
}

#[test]
fn test_same_name_in_a_few_folders_is_reported() {
    let mut fx = Fixture::new();
    for i in 0..3 {
        fx.put(&format!("proj{i}/年度总结.pdf"));
    }
    assert_eq!(
        name_groups(fx.root()),
        vec![vec!["年度总结.pdf", "年度总结.pdf", "年度总结.pdf"]]
    );
}

#[test]
fn test_base_and_numbered_variants() {
    let mut fx = Fixture::new();
    for rel in [
        "report.docx",
        "report_1.docx",
        "report_2.docx",
        "预算(2025).xlsx",
        "预算.xlsx",
    ] {
        fx.put(rel);
    }
    assert_eq!(
        name_groups(fx.root()),
        vec![
            vec!["report.docx", "report_1.docx", "report_2.docx"],
            vec!["预算(2025).xlsx", "预算.xlsx"]
        ]
    );
}

#[test]
fn test_similar_names_need_same_directory() {
    let mut fx = Fixture::new();
    fx.put("a/第一季度报告.pdf");
    fx.put("b/第一季度报告修改版.pdf");
    assert!(name_groups(fx.root()).is_empty());
}

#[test]
fn test_similar_names_in_same_directory() {
    let mut fx = Fixture::new();
    fx.put("第一季度报告.pdf");
    fx.put("第一季度报告_修改版.pdf");
    assert_eq!(name_groups(fx.root()).len(), 1);
}

#[test]
fn test_threshold() {
    let mut fx = Fixture::new();
    fx.put("abcdef.pdf");
    fx.put("abcdefgh.pdf"); // 对 abcdef 相似度 6/7 ≈ 86%
    fx.put("abcdwxyz.pdf"); // 对 abcdef 相似度 4/6 ≈ 67%
    assert_eq!(
        name_groups_with(fx.root(), |o| o.threshold = 0.8),
        vec![vec!["abcdef.pdf", "abcdefgh.pdf"]]
    );
    assert!(name_groups_with(fx.root(), |o| o.threshold = 0.9).is_empty());
}

#[test]
fn test_similarity_is_transitive() {
    let mut fx = Fixture::new();
    fx.put("abcdef.pdf");
    fx.put("abcdefgh.pdf"); // 与 abcdef 相似度 ≈ 86%
    fx.put("abcdefghijkl.pdf"); // 与 abcdefgh 相似度 8/10 = 80%
    let groups = name_groups_with(fx.root(), |o| o.threshold = 0.8);
    assert_eq!(groups[0].len(), 3);
}

#[test]
fn test_series_members_do_not_bridge_other_files() {
    let mut fx = Fixture::new();
    for i in 1..=9 {
        fx.put(&format!("IMG_{i:04}.jpg"));
    }
    fx.put("report.docx");
    fx.put("report_v2.docx");
    assert_eq!(
        name_groups(fx.root()),
        vec![vec!["report.docx", "report_v2.docx"]]
    );
}

#[test]
fn test_hash_group_not_repeated_as_name_group() {
    let fx = Fixture::new();
    let blob = b"identical";
    write(fx.root(), "a/年度总结.pdf", blob);
    write(fx.root(), "b/年度总结.pdf", blob);
    let res = scan(fx.root());
    let summary: Vec<(String, usize)> = res
        .groups
        .iter()
        .map(|g| (g.reason.clone(), g.files.len()))
        .collect();
    assert_eq!(summary, vec![("hash".to_string(), 2)]);
}

// ---------------------------------------------------------------- 系统文件

fn set_hidden(path: &Path) {
    let status = std::process::Command::new("attrib")
        .arg("+h")
        .arg("+s")
        .arg(path)
        .status()
        .unwrap();
    assert!(status.success());
}

#[test]
fn test_hidden_and_system_files_skipped() {
    let tmp = TempDir::new();
    let root = tmp.path();
    for rel in ["a/desktop.ini", "b/desktop.ini"] {
        let p = write(root, rel, b"same");
        set_hidden(&p);
    }
    write(root, "a/normal.txt", b"same");
    write(root, "b/normal.txt", b"same");
    let res = scan_with(root, |o| o.skip_system = true);
    assert_eq!(
        res.groups.iter().map(names).collect::<Vec<_>>(),
        vec![vec!["normal.txt", "normal.txt"]]
    );
    assert_eq!(res.total_files, 2);
}

#[test]
fn test_hidden_files_kept_when_not_skipping() {
    let tmp = TempDir::new();
    let root = tmp.path();
    for rel in ["a/desktop.ini", "b/desktop.ini"] {
        let p = write(root, rel, b"same");
        set_hidden(&p);
    }
    let res = scan_with(root, |o| {
        o.skip_system = false;
        o.check_name = false;
    });
    assert_eq!(
        res.groups.iter().map(names).collect::<Vec<_>>(),
        vec![vec!["desktop.ini", "desktop.ini"]]
    );
}

#[test]
fn test_hidden_directory_skipped() {
    let tmp = TempDir::new();
    let root = tmp.path();
    write(root, "a/normal.txt", b"same");
    write(root, "secret/inside.txt", b"same");
    set_hidden(&root.join("secret"));
    let res = scan_with(root, |o| o.skip_system = true);
    assert_eq!(res.total_files, 1);
}

#[test]
fn test_hidden_directory_kept_when_not_skipping() {
    let tmp = TempDir::new();
    let root = tmp.path();
    write(root, "a/normal.txt", b"same");
    write(root, "secret/inside.txt", b"same");
    set_hidden(&root.join("secret"));
    let res = scan_with(root, |o| o.skip_system = false);
    assert_eq!(res.total_files, 2);
}

#[test]
fn test_recycle_bin_folder_never_scanned() {
    let tmp = TempDir::new();
    let root = tmp.path();
    write(root, "$RECYCLE.BIN/S-1-5-21/old.txt", b"same");
    write(root, "new.txt", b"same");
    let res = scan_with(root, |o| o.check_name = false);
    assert_eq!(res.total_files, 1);
}

#[test]
fn test_not_recursive() {
    let tmp = TempDir::new();
    let root = tmp.path();
    write(root, "a.txt", b"same");
    write(root, "sub/b.txt", b"same");
    let mut opts = ScanOptions::new(root);
    opts.recursive = false;
    opts.check_name = false;
    let res = scan_folder(&opts, &mut |_| {}, &|| false).unwrap();
    assert_eq!(res.total_files, 1);
}

// ---------------------------------------------------------------- 进度与取消

#[test]
fn test_stages_and_byte_progress() {
    let tmp = TempDir::new();
    let root = tmp.path();
    let mut blob = Vec::with_capacity(2 * 1024 * 1024);
    for _ in 0..8192 {
        blob.extend(0..=255u8);
    }
    write(root, "a/big.bin", &blob);
    write(root, "b/big.bin", &blob);

    let mut events: Vec<(Stage, u64, u64)> = Vec::new();
    let mut opts = ScanOptions::new(root);
    opts.recursive = true;
    scan_folder(
        &opts,
        &mut |p| events.push((p.stage, p.done, p.total)),
        &|| false,
    )
    .unwrap();

    assert_eq!(events.first().unwrap().0, Stage::Collect);
    assert_eq!(events.last().unwrap().0, Stage::Done);

    for (stage, total) in [
        (Stage::Hash, 2 * PARTIAL_BYTES),
        (Stage::Verify, 2 * blob.len() as u64),
    ] {
        let of: Vec<&(Stage, u64, u64)> = events.iter().filter(|e| e.0 == stage).collect();
        assert!(!of.is_empty(), "{stage:?}");
        assert!(of.iter().all(|e| e.2 == total), "{stage:?}");
        let mut prev = 0;
        for e in &of {
            assert!(e.1 >= prev, "{stage:?} done not monotonic");
            prev = e.1;
        }
        assert_eq!(of.last().unwrap().1, total, "{stage:?}");
    }
}

#[test]
fn test_verify_only_counts_files_that_need_a_full_read() {
    let tmp = TempDir::new();
    let root = tmp.path();
    let mut head = Vec::new();
    for _ in 0..256 {
        head.extend(0..=255u8); // 64 KB
    }
    let mut a = head.clone();
    a.extend(std::iter::repeat(b'a').take(65536));
    let mut b = head.clone();
    b.extend(std::iter::repeat(b'b').take(65536));
    let c = a.clone();
    let mut d = vec![0xffu8; 131072];
    d.truncate(131072);
    write(root, "a.bin", &a);
    write(root, "b.bin", &b);
    write(root, "c.bin", &c);
    write(root, "d.bin", &d);

    let mut totals: Vec<u64> = Vec::new();
    let mut opts = ScanOptions::new(root);
    opts.recursive = true;
    scan_folder(
        &opts,
        &mut |p| {
            if p.stage == Stage::Verify {
                totals.push(p.total);
            }
        },
        &|| false,
    )
    .unwrap();
    let expected: Vec<u64> = vec![3 * 131072];
    assert!(totals.iter().all(|t| expected.contains(t)));
    assert!(!totals.is_empty());

    let res = scan(root);
    assert_eq!(
        res.groups.iter().map(names).collect::<Vec<_>>(),
        vec![vec!["a.bin", "c.bin"]]
    );
}

#[test]
fn test_cancel_during_hash_of_a_huge_file() {
    let tmp = TempDir::new();
    let root = tmp.path();
    // 稀疏式的空文件，不占磁盘
    let big = root.join("a").join("big.bin");
    fs::create_dir_all(big.parent().unwrap()).unwrap();
    fs::File::create(&big).unwrap().set_len(600 * 1024 * 1024).unwrap();
    let big2 = root.join("b").join("big.bin");
    fs::create_dir_all(big2.parent().unwrap()).unwrap();
    fs::File::create(&big2).unwrap().set_len(600 * 1024 * 1024).unwrap();

    let calls = AtomicUsize::new(0);
    let cancel = || calls.fetch_add(1, Ordering::SeqCst) + 1 > 5;
    let mut opts = ScanOptions::new(root);
    opts.recursive = true;
    opts.check_name = false;
    let t0 = Instant::now();
    let err = scan_folder(&opts, &mut |_| {}, &cancel).unwrap_err();
    assert_eq!(err, ScanError::Cancelled);
    assert!(t0.elapsed() < Duration::from_secs(5));
}

#[test]
fn test_cancel_before_hash() {
    let tmp = TempDir::new();
    let root = tmp.path();
    write(root, "a.bin", b"same");
    write(root, "b.bin", b"same");
    let mut opts = ScanOptions::new(root);
    opts.recursive = true;
    let err = scan_folder(&opts, &mut |_| {}, &|| true).unwrap_err();
    assert_eq!(err, ScanError::Cancelled);
}

#[test]
fn test_missing_folder() {
    let tmp = TempDir::new();
    let mut opts = ScanOptions::new(tmp.path().join("nope"));
    opts.recursive = true;
    let err = scan_folder(&opts, &mut |_| {}, &|| false).unwrap_err();
    assert!(matches!(err, ScanError::InvalidFolder(_)));
}

// ---------------------------------------------------------------- 删除

fn paths_of(root: &Path, n: usize) -> Vec<String> {
    (0..n)
        .map(|i| {
            write(root, &format!("f{i:02}.txt"), b"data")
                .to_string_lossy()
                .into_owned()
        })
        .collect()
}

#[test]
fn test_permanent_delete() {
    let tmp = TempDir::new();
    let root = tmp.path();
    let paths = paths_of(root, 5);
    let missing = root.join("gone.txt").to_string_lossy().into_owned();
    let mut all = paths.clone();
    all.push(missing);
    let mut seen: Vec<usize> = Vec::new();
    let res = delete_files(&all, false, None, &mut |d, _t, _p| seen.push(d));
    let mut deleted_sorted = res.deleted.clone();
    deleted_sorted.sort();
    let mut paths_sorted = paths.clone();
    paths_sorted.sort();
    assert_eq!(deleted_sorted, paths_sorted);
    assert_eq!(res.failed.len(), 1);
    assert!(paths.iter().all(|p| !Path::new(p).exists()));
    assert_eq!(seen.last().copied(), Some(6));
}

#[test]
fn test_permanent_delete_readonly_file() {
    let tmp = TempDir::new();
    let root = tmp.path();
    let path = write(root, "readonly.txt", b"data");
    let mut perms = fs::metadata(&path).unwrap().permissions();
    perms.set_readonly(true);
    fs::set_permissions(&path, perms).unwrap();
    let p = path.to_string_lossy().into_owned();
    let res = delete_files(&[p.clone()], false, None, &mut |_, _, _| {});
    assert_eq!(res.deleted, vec![p]);
    assert!(!path.exists());
}

#[test]
fn test_empty_list() {
    let res = delete_files(&[], false, None, &mut |_, _, _| {});
    assert_eq!(res, dupchecker_core::DeleteResult::default());
}

#[test]
fn test_batch_recycle() {
    if std::env::var("DUPCHECKER_TEST_TRASH").is_err() {
        eprintln!("跳过回收站测试（设置 DUPCHECKER_TEST_TRASH=1 后运行）");
        return;
    }
    let tmp = TempDir::new();
    let root = tmp.path();
    let mut paths = Vec::new();
    for i in 0..8 {
        paths.push(
            write(root, &format!("trash{i:02}.txt"), b"to be recycled")
                .to_string_lossy()
                .into_owned(),
        );
    }
    let missing = root.join("missing.txt").to_string_lossy().into_owned();
    let mut all = paths.clone();
    all.push(missing.clone());
    let res = delete_files(&all, true, None, &mut |_, _, _| {});
    let mut deleted_sorted = res.deleted.clone();
    deleted_sorted.sort();
    let mut paths_sorted = paths.clone();
    paths_sorted.sort();
    assert_eq!(deleted_sorted, paths_sorted);
    assert_eq!(res.failed.len(), 1);
    assert_eq!(res.failed[0].path, missing);
    assert!(paths.iter().all(|p| !Path::new(p).exists()));
    assert!(!res.cancelled);
}
