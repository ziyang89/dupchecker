//! 文件名相似度：忠实复刻 Python `difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()`。
//!
//! 公式是 `2.0 * M / (len(a) + len(b))`，其中 M 是「最长匹配块」递归拆解后
//! 所有匹配字符的总数。算法与 CPython 的 difflib 一致，保证与旧版判重结果相同。

use std::collections::HashMap;

/// 两个字符串的相似度，范围 0.0 ~ 1.0。
pub fn ratio(a: &str, b: &str) -> f64 {
    let a: Vec<char> = a.chars().collect();
    let b: Vec<char> = b.chars().collect();
    if a.is_empty() && b.is_empty() {
        return 1.0;
    }
    let matched = matching_chars(&a, &b);
    2.0 * matched as f64 / (a.len() + b.len()) as f64
}

fn matching_chars(a: &[char], b: &[char]) -> usize {
    // b2j: 字符 -> 它在 b 里出现的所有位置（升序）
    let mut b2j: HashMap<char, Vec<usize>> = HashMap::new();
    for (j, &c) in b.iter().enumerate() {
        b2j.entry(c).or_default().push(j);
    }

    // 与 difflib.get_matching_blocks 相同的分治顺序：队列（栈）里存待处理的区间。
    let mut queue: Vec<(usize, usize, usize, usize)> = vec![(0, a.len(), 0, b.len())];
    let mut total = 0usize;
    while let Some((alo, ahi, blo, bhi)) = queue.pop() {
        let (i, j, k) = find_longest_match(a, b, &b2j, alo, ahi, blo, bhi);
        if k > 0 {
            total += k;
            if alo < i && blo < j {
                queue.push((alo, i, blo, j));
            }
            if i + k < ahi && j + k < bhi {
                queue.push((i + k, ahi, j + k, bhi));
            }
        }
    }
    total
}

fn find_longest_match(
    a: &[char],
    b: &[char],
    b2j: &HashMap<char, Vec<usize>>,
    alo: usize,
    ahi: usize,
    blo: usize,
    bhi: usize,
) -> (usize, usize, usize) {
    let mut besti = alo;
    let mut bestj = blo;
    let mut bestsize = 0usize;
    let mut j2len: HashMap<usize, usize> = HashMap::new();

    for i in alo..ahi {
        let mut newj2len: HashMap<usize, usize> = HashMap::new();
        if let Some(js) = b2j.get(&a[i]) {
            for &j in js {
                if j < blo {
                    continue;
                }
                if j >= bhi {
                    break;
                }
                let prev = if j == 0 {
                    0
                } else {
                    j2len.get(&(j - 1)).copied().unwrap_or(0)
                };
                let k = prev + 1;
                newj2len.insert(j, k);
                if k > bestsize {
                    besti = i + 1 - k;
                    bestj = j + 1 - k;
                    bestsize = k;
                }
            }
        }
        j2len = newj2len;
    }

    // 向两侧扩展（与 difflib 一致；没有 junk 时这一步保证块最长）
    while besti > alo && bestj > blo && a[besti - 1] == b[bestj - 1] {
        besti -= 1;
        bestj -= 1;
        bestsize += 1;
    }
    while besti + bestsize < ahi
        && bestj + bestsize < bhi
        && a[besti + bestsize] == b[bestj + bestsize]
    {
        bestsize += 1;
    }
    (besti, bestj, bestsize)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn approx(a: f64, b: f64) -> bool {
        (a - b).abs() < 1e-9
    }

    #[test]
    fn matches_python_difflib_examples() {
        assert!(approx(ratio("abcdef", "abcdefgh"), 12.0 / 14.0));
        assert!(approx(ratio("abcdefgh", "abcdefghijkl"), 16.0 / 20.0));
        assert!(approx(ratio("abcdef", "abcdwxyz"), 8.0 / 14.0));
        assert!(approx(ratio("abc", "xyz"), 0.0));
        assert!(approx(ratio("abc", "abc"), 1.0));
        assert!(approx(ratio("", ""), 1.0));
        assert!(approx(ratio("abc", "xabcx"), 6.0 / 8.0));
        // 乱序：匹配块要递归找
        assert!(approx(ratio("abcd", "acbd"), 6.0 / 8.0));
    }
}
