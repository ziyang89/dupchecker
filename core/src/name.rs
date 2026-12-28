//! 文件名的归一化与连号模板。
//!
//! 与旧版 Python 实现逐条对应（正则的含义见各常量的注释），
//! 保证「名称相似」的判定结果与之前完全一致。

use regex::Regex;
use std::sync::OnceLock;

fn re_num_suffix() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    // (1)、（2）、[3]、【4】 这类编号后缀
    RE.get_or_init(|| Regex::new(r"[(\u{FF08}\[【]\s*\d+\s*[)\u{FF09}\]】]").unwrap())
}

fn re_version() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"v\d+").unwrap())
}

fn re_copy_head() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"^copy\s+of\s+").unwrap())
}

fn re_sep() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"[\s\-_\.]+").unwrap())
}

fn re_digits() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"\d+").unwrap())
}

/// 副本/版本标记（英文词）。要求左侧不紧挨字母数字，所以 copyright / newest 不受影响。
const COPY_WORDS_EN: [&str; 3] = ["copy", "final", "new"];
/// 副本/版本标记（中文）。
const COPY_WORDS_ZH: [&str; 8] = ["副本", "複本", "复制", "複製", "拷贝", "拷貝", "最终", "最終"];

/// Python `os.path.splitext` 的等价实现（Windows 分隔符 `\` 和 `/` 都认）。
/// 返回 (主名, 扩展名)；扩展名含前导的点，没有扩展名时为空串。
pub fn splitext(path: &str) -> (&str, &str) {
    let sep_index = path
        .rfind(|c| c == '/' || c == '\\')
        .map(|i| i as isize)
        .unwrap_or(-1);
    if let Some(dot) = path.rfind('.') {
        let dot_i = dot as isize;
        if dot_i > sep_index {
            // 跳过紧跟在分隔符后的所有前导点：".bashrc"、"..c" 不算有扩展名
            let mut fi = (sep_index + 1) as usize;
            while fi < dot {
                if path.as_bytes()[fi] != b'.' {
                    return (&path[..dot], &path[dot..]);
                }
                fi += 1;
            }
        }
    }
    (path, "")
}

fn is_ascii_alnum(c: char) -> bool {
    c.is_ascii_alphanumeric()
}

/// 去掉末尾的副本/版本标记（对应旧版 `_RE_COPY_TAIL`），返回去掉后的字符串。
fn strip_copy_tail(name: &str) -> Option<String> {
    let is_sep = |c: char| c.is_whitespace() || c == '-' || c == '_';
    for word in COPY_WORDS_EN {
        if let Some(start) = name.strip_suffix(word).map(|p| p.len()) {
            // 英文词要求左侧不紧挨字母数字（(?<![a-z0-9])）
            let prev = name[..start].chars().next_back();
            if let Some(c) = prev {
                if is_ascii_alnum(c) {
                    continue;
                }
            }
            let trimmed = name[..start].trim_end_matches(is_sep);
            return Some(trimmed.to_string());
        }
    }
    for word in COPY_WORDS_ZH {
        if let Some(start) = name.strip_suffix(word).map(|p| p.len()) {
            let trimmed = name[..start].trim_end_matches(is_sep);
            return Some(trimmed.to_string());
        }
    }
    None
}

/// 去掉 `v2`、`v10` 这类版本标记（对应旧版 `(?<![a-z0-9])v\d+(?![a-z0-9])`）。
fn strip_version(name: &str) -> String {
    let mut out = String::with_capacity(name.len());
    let mut last = 0usize;
    for m in re_version().find_iter(name) {
        let start = m.start();
        let end = m.end();
        let prev = name[..start].chars().next_back();
        let next = name[end..].chars().next();
        let ok = prev.map(|c| !is_ascii_alnum(c)).unwrap_or(true)
            && next.map(|c| !is_ascii_alnum(c)).unwrap_or(true);
        if ok {
            out.push_str(&name[last..start]);
            last = end;
        }
    }
    out.push_str(&name[last..]);
    out
}

/// 把文件名归一化，去掉副本标记/编号，用于「文件名相似」判定。
///
/// 末尾的 (1)、(2)、- 副本、_copy、_v2、_final 等都视为同一份文件的副本/版本：
/// photo.jpg、photo(1).jpg、photo - 副本.jpg 归一化后都是 photo。
/// 不去掉 _1、-1 这类裸编号：IMG_0001、track-01 去掉后所有照片/曲目都会变成同一个名字。
pub fn normalize_name(filename: &str) -> String {
    let (stem, _ext) = splitext(filename);
    let mut name = stem.to_lowercase();
    loop {
        let mut new = re_num_suffix().replace_all(&name, "").into_owned();
        new = strip_version(&new);
        if let Some(stripped) = strip_copy_tail(&new) {
            new = stripped;
        }
        new = re_copy_head().replace(&new, "").trim().to_string();
        if new == name {
            break;
        }
        name = new;
    }
    re_sep().replace_all(&name, "").into_owned()
}

/// 连号模板：把归一化名里的数字串换成 #。
///
/// IMG_0001、IMG_0002、IMG_0003 - 副本 的模板都是 img#：
/// 它们是连号系列里的不同文件，彼此不算重复。
pub fn name_template(filename: &str) -> String {
    re_digits().replace_all(&normalize_name(filename), "#").into_owned()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn splitext_matches_python() {
        assert_eq!(splitext("photo.jpg"), ("photo", ".jpg"));
        assert_eq!(splitext("a.b.c"), ("a.b", ".c"));
        assert_eq!(splitext(".bashrc"), (".bashrc", ""));
        assert_eq!(splitext("..c"), ("..c", ""));
        assert_eq!(splitext("a..b"), ("a.", ".b"));
        assert_eq!(splitext("a."), ("a", "."));
        assert_eq!(splitext("noext"), ("noext", ""));
        assert_eq!(splitext(r"C:\dir\file.txt"), (r"C:\dir\file", ".txt"));
    }
}
