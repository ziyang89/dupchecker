//! 重复文件检查器的核心逻辑（不依赖界面）。
//!
//! 职责：扫描文件夹、判定重复、删除文件。
//!
//! 判定重复的两种方式（满足任一即视为重复）:
//!   1. 哈希相同   : 文件内容完全一致（SHA-256）。
//!   2. 文件名相似 : 同扩展名下，归一化后相同（如 photo.jpg 与 photo(1).jpg），
//!                  或同目录内模糊相似度达到阈值（如 report.pdf 与 report_v2.pdf）。
//!
//! 文件名判重有两道保险，避免把不相干的文件成组误报:
//!   - 只在同扩展名之间比较。
//!   - 排除「连号系列」，以及归一化后同名过多的同类资源文件。
//!
//! 性能优化：只对「大小相同」的文件计算哈希——大小不同的文件内容必然不同，
//! 无需读盘；大小相同的再先比开头 64KB，只有开头也一致的才读完整文件。

pub mod delete;
pub mod human;
pub mod name;
pub mod scan;
pub mod similarity;

pub use delete::{delete_files, DeleteResult, FailedItem};
pub use human::human_size;
pub use name::{name_template, normalize_name};
pub use scan::{
    scan_folder, FileRecord, Group, Progress, ScanError, ScanOptions, ScanResult, Stage,
    FUZZY_BUCKET_LIMIT, PARTIAL_BYTES, SERIES_LIMIT,
};
