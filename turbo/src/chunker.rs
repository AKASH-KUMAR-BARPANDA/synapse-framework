use memchr::memmem;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use rayon::prelude::*;
use sha2::{Digest, Sha256};
use std::collections::VecDeque;

#[inline]
pub(crate) fn py_is_whitespace(c: char) -> bool {
    c.is_whitespace() || matches!(c, '\x1c' | '\x1d' | '\x1e' | '\x1f')
}

#[inline]
pub(crate) fn py_strip(s: &str) -> &str {
    s.trim_matches(py_is_whitespace)
}

#[derive(Copy, Clone, Debug, PartialEq, Eq)]
pub enum KeepSeparator {
    None,
    Start,
    End,
}

struct CharOffsetIndex<'a> {
    base_ptr: usize,
    prefix: Option<Vec<u32>>,
    _marker: std::marker::PhantomData<&'a str>,
}

impl<'a> CharOffsetIndex<'a> {
    fn new(text: &'a str) -> Self {
        if text.is_ascii() {
            return Self {
                base_ptr: text.as_ptr() as usize,
                prefix: None,
                _marker: std::marker::PhantomData,
            };
        }
        let mut prefix = vec![0_u32; text.len() + 1];
        let mut count = 0_u32;
        for (byte_idx, ch) in text.char_indices() {
            prefix[byte_idx] = count;
            count += 1;
            let next_byte = byte_idx + ch.len_utf8();
            for b in (byte_idx + 1)..next_byte {
                prefix[b] = count;
            }
        }
        prefix[text.len()] = count;
        Self {
            base_ptr: text.as_ptr() as usize,
            prefix: Some(prefix),
            _marker: std::marker::PhantomData,
        }
    }

    #[inline]
    fn char_len(&self, sub: &str) -> usize {
        match &self.prefix {
            None => sub.len(),
            Some(prefix) => {
                let start = sub.as_ptr() as usize - self.base_ptr;
                let end = start + sub.len();
                (prefix[end] - prefix[start]) as usize
            }
        }
    }
}

const HEX_LOWER: &[u8; 16] = b"0123456789abcdef";

#[inline]
fn digest_to_hex_prefix(digest: &[u8], hex_len: usize) -> String {
    let capped = hex_len.min(digest.len() * 2);
    let mut out = String::with_capacity(capped);
    for &byte in digest {
        if out.len() >= capped {
            break;
        }
        out.push(HEX_LOWER[(byte >> 4) as usize] as char);
        if out.len() >= capped {
            break;
        }
        out.push(HEX_LOWER[(byte & 0x0f) as usize] as char);
    }
    out
}

#[inline]
pub fn sha256_prefix_core(text: &str, hex_len: usize) -> String {
    let mut hasher = Sha256::new();
    hasher.update(text.as_bytes());
    let digest = hasher.finalize();
    digest_to_hex_prefix(&digest, hex_len)
}

#[inline]
fn chunk_id_sha256(source: &str, doc_id: &str, idx: usize) -> String {
    let mut hasher = Sha256::new();
    hasher.update(source.as_bytes());
    hasher.update(b":");
    hasher.update(doc_id.as_bytes());
    hasher.update(b":");
    let mut buf = [0u8; 24];
    let mut n = idx;
    let mut pos = buf.len();
    if n == 0 {
        pos -= 1;
        buf[pos] = b'0';
    } else {
        while n > 0 {
            pos -= 1;
            buf[pos] = b'0' + (n % 10) as u8;
            n /= 10;
        }
    }
    hasher.update(&buf[pos..]);
    let digest = hasher.finalize();
    digest_to_hex_prefix(&digest, 16)
}

#[pyfunction]
#[pyo3(signature = (text, hex_len=16))]
pub fn sha256_prefix(text: &str, hex_len: usize) -> String {
    sha256_prefix_core(text, hex_len)
}

fn join_docs(current_doc: &VecDeque<(&str, usize)>, sep: &str, strip_ws: bool) -> Option<String> {
    if current_doc.is_empty() {
        return None;
    }
    let total_bytes: usize = current_doc.iter().map(|(s, _)| s.len()).sum::<usize>()
        + sep.len() * current_doc.len().saturating_sub(1);
    let mut buf = String::with_capacity(total_bytes);
    for (i, (part, _)) in current_doc.iter().enumerate() {
        if i > 0 && !sep.is_empty() {
            buf.push_str(sep);
        }
        buf.push_str(part);
    }
    if strip_ws {
        let trimmed = py_strip(&buf);
        if trimmed.is_empty() {
            None
        } else if trimmed.len() == buf.len() {
            Some(buf)
        } else {
            Some(trimmed.to_string())
        }
    } else if buf.is_empty() {
        None
    } else {
        Some(buf)
    }
}

#[pyclass(module = "synapse_turbo")]
#[derive(Clone)]
pub struct TurboChunker {
    chunk_size: usize,
    chunk_overlap: usize,
    separators: Vec<String>,
    keep_separator: KeepSeparator,
    strip_whitespace: bool,
}

impl TurboChunker {
    pub fn new_core(
        chunk_size: usize,
        chunk_overlap: usize,
        separators: Option<Vec<String>>,
        keep_separator: KeepSeparator,
        strip_whitespace: bool,
    ) -> Result<Self, String> {
        if chunk_size == 0 {
            return Err(format!("chunk_size must be > 0, got {chunk_size}"));
        }
        if chunk_overlap > chunk_size {
            return Err(format!(
                "Got a larger chunk overlap ({chunk_overlap}) than chunk size ({chunk_size}), should be smaller."
            ));
        }
        let seps = separators.unwrap_or_else(|| {
            vec![
                "\n\n".to_string(),
                "\n".to_string(),
                ". ".to_string(),
                "? ".to_string(),
                "! ".to_string(),
                " ".to_string(),
                "".to_string(),
            ]
        });
        if seps.is_empty() {
            return Err("separators must not be empty".to_string());
        }
        Ok(Self {
            chunk_size,
            chunk_overlap,
            separators: seps,
            keep_separator,
            strip_whitespace,
        })
    }

    fn merge_splits(
        &self,
        splits: &[(&str, usize)],
        sep: &str,
        sep_len: usize,
    ) -> Vec<String> {
        let mut docs = Vec::new();
        let mut current_doc: VecDeque<(&str, usize)> = VecDeque::new();
        let mut total = 0usize;

        for &(d, len_) in splits {
            let extra = if current_doc.is_empty() { 0 } else { sep_len };
            if total + len_ + extra > self.chunk_size && !current_doc.is_empty() {
                if let Some(doc) = join_docs(&current_doc, sep, self.strip_whitespace) {
                    docs.push(doc);
                }
                while total > self.chunk_overlap
                    || (total + len_ + if current_doc.is_empty() { 0 } else { sep_len }
                        > self.chunk_size
                        && total > 0)
                {
                    if let Some((_, front_len)) = current_doc.pop_front() {
                        let pop_sep = if current_doc.is_empty() { 0 } else { sep_len };
                        total -= front_len + pop_sep;
                    }
                }
            }
            let add_sep = if current_doc.is_empty() { 0 } else { sep_len };
            current_doc.push_back((d, len_));
            total += len_ + add_sep;
        }
        if let Some(doc) = join_docs(&current_doc, sep, self.strip_whitespace) {
            docs.push(doc);
        }
        docs
    }

    fn split_text_with_sep<'a>(
        text: &'a str,
        sep: &str,
        finder: Option<&memmem::Finder<'_>>,
        keep: KeepSeparator,
    ) -> Vec<&'a str> {
        if sep.is_empty() {
            return text
                .char_indices()
                .map(|(i, c)| &text[i..i + c.len_utf8()])
                .collect();
        }
        let bytes = text.as_bytes();
        let sep_len = sep.len();
        let owned_finder;
        let f = match finder {
            Some(f) => f,
            None => {
                owned_finder = memmem::Finder::new(sep.as_bytes());
                &owned_finder
            }
        };
        let mut out = Vec::new();
        let mut pos = 0usize;

        match keep {
            KeepSeparator::Start => {
                let mut seg_start = 0usize;
                while let Some(rel) = f.find(&bytes[pos..]) {
                    let match_start = pos + rel;
                    let slice = &text[seg_start..match_start];
                    if !slice.is_empty() {
                        out.push(slice);
                    }
                    seg_start = match_start;
                    pos = match_start + sep_len;
                }
                let tail = &text[seg_start..];
                if !tail.is_empty() {
                    out.push(tail);
                }
            }
            KeepSeparator::End => {
                while let Some(rel) = f.find(&bytes[pos..]) {
                    let match_end = pos + rel + sep_len;
                    let slice = &text[pos..match_end];
                    if !slice.is_empty() {
                        out.push(slice);
                    }
                    pos = match_end;
                }
                let tail = &text[pos..];
                if !tail.is_empty() {
                    out.push(tail);
                }
            }
            KeepSeparator::None => {
                while let Some(rel) = f.find(&bytes[pos..]) {
                    let match_start = pos + rel;
                    let slice = &text[pos..match_start];
                    if !slice.is_empty() {
                        out.push(slice);
                    }
                    pos = match_start + sep_len;
                }
                let tail = &text[pos..];
                if !tail.is_empty() {
                    out.push(tail);
                }
            }
        }
        out
    }

    fn split_recursive<'a>(
        &self,
        text: &'a str,
        separators: &[String],
        finders: &[Option<memmem::Finder<'_>>],
        idx: &CharOffsetIndex<'_>,
        out: &mut Vec<String>,
    ) {
        let mut separator = separators.last().map(|s| s.as_str()).unwrap_or("");
        let mut chosen_finder: Option<&memmem::Finder<'_>> =
            finders.last().and_then(|f| f.as_ref());
        let mut new_separators: &[String] = &[];
        let mut new_finders: &[Option<memmem::Finder<'_>>] = &[];

        for (i, s_) in separators.iter().enumerate() {
            if s_.is_empty() {
                separator = s_.as_str();
                chosen_finder = None;
                break;
            }
            let f_ref = finders[i].as_ref();
            let matched = match f_ref {
                Some(f) => f.find(text.as_bytes()).is_some(),
                None => memmem::find(text.as_bytes(), s_.as_bytes()).is_some(),
            };
            if matched {
                separator = s_.as_str();
                chosen_finder = f_ref;
                new_separators = &separators[i + 1..];
                new_finders = &finders[i + 1..];
                break;
            }
        }

        let splits = Self::split_text_with_sep(text, separator, chosen_finder, self.keep_separator);
        let join_sep = if self.keep_separator != KeepSeparator::None {
            ""
        } else {
            separator
        };
        let join_sep_len = if join_sep.is_empty() {
            0
        } else {
            join_sep.chars().count()
        };

        let mut good_splits: Vec<(&'a str, usize)> = Vec::new();
        for s in splits {
            let s_len = idx.char_len(s);
            if s_len < self.chunk_size {
                good_splits.push((s, s_len));
            } else {
                if !good_splits.is_empty() {
                    out.extend(self.merge_splits(&good_splits, join_sep, join_sep_len));
                    good_splits.clear();
                }
                if new_separators.is_empty() {
                    out.push(s.to_string());
                } else {
                    self.split_recursive(s, new_separators, new_finders, idx, out);
                }
            }
        }
        if !good_splits.is_empty() {
            out.extend(self.merge_splits(&good_splits, join_sep, join_sep_len));
        }
    }

    pub fn split_text_core(&self, text: &str) -> Vec<String> {
        if text.is_empty() {
            return Vec::new();
        }
        let idx = CharOffsetIndex::new(text);
        let finders: Vec<Option<memmem::Finder<'_>>> = self
            .separators
            .iter()
            .map(|s| {
                if s.is_empty() {
                    None
                } else {
                    Some(memmem::Finder::new(s.as_bytes()))
                }
            })
            .collect();
        let mut out = Vec::new();
        self.split_recursive(text, &self.separators, &finders, &idx, &mut out);
        out
    }

    pub fn chunk_text_records_core(
        &self,
        text: &str,
        source: &str,
        parent_id: Option<&str>,
    ) -> (String, Vec<(String, usize, String)>) {
        let clean = py_strip(text);
        if clean.is_empty() {
            return (String::new(), Vec::new());
        }
        let doc_id = match parent_id {
            Some(pid) if !pid.is_empty() => pid.to_string(),
            _ => sha256_prefix_core(clean, 12),
        };
        let chunks = self.split_text_core(clean);
        let records = if chunks.len() >= 128 {
            chunks
                .into_par_iter()
                .enumerate()
                .map(|(idx, chunk)| {
                    let cid = chunk_id_sha256(source, &doc_id, idx);
                    (chunk, idx, cid)
                })
                .collect()
        } else {
            chunks
                .into_iter()
                .enumerate()
                .map(|(idx, chunk)| {
                    let cid = chunk_id_sha256(source, &doc_id, idx);
                    (chunk, idx, cid)
                })
                .collect()
        };
        (doc_id, records)
    }
}

#[pymethods]
impl TurboChunker {
    #[new]
    #[pyo3(signature = (chunk_size=280, chunk_overlap=30, separators=None, keep_separator=None, strip_whitespace=true))]
    fn new(
        chunk_size: isize,
        chunk_overlap: isize,
        separators: Option<Vec<String>>,
        keep_separator: Option<&Bound<'_, PyAny>>,
        strip_whitespace: bool,
    ) -> PyResult<Self> {
        if chunk_size <= 0 {
            return Err(PyValueError::new_err(format!(
                "chunk_size must be > 0, got {chunk_size}"
            )));
        }
        if chunk_overlap < 0 {
            return Err(PyValueError::new_err(format!(
                "chunk_overlap must be >= 0, got {chunk_overlap}"
            )));
        }
        let keep = match keep_separator {
            None => KeepSeparator::Start,
            Some(obj) => {
                if let Ok(b) = obj.extract::<bool>() {
                    if b {
                        KeepSeparator::Start
                    } else {
                        KeepSeparator::None
                    }
                } else if let Ok(s) = obj.extract::<String>() {
                    match s.as_str() {
                        "start" => KeepSeparator::Start,
                        "end" => KeepSeparator::End,
                        _ => {
                            return Err(PyValueError::new_err(format!(
                                "Unsupported keep_separator string: {s:?}"
                            )));
                        }
                    }
                } else {
                    return Err(PyValueError::new_err(
                        "keep_separator must be a bool or 'start'/'end'",
                    ));
                }
            }
        };

        Self::new_core(
            chunk_size as usize,
            chunk_overlap as usize,
            separators,
            keep,
            strip_whitespace,
        )
        .map_err(PyValueError::new_err)
    }

    #[getter]
    fn chunk_size(&self) -> usize {
        self.chunk_size
    }

    #[getter]
    fn chunk_overlap(&self) -> usize {
        self.chunk_overlap
    }

    fn split_text(&self, py: Python<'_>, text: &str) -> Vec<String> {
        py.allow_threads(|| self.split_text_core(text))
    }

    #[pyo3(signature = (text, source="text", parent_id=None))]
    fn chunk_text_records(
        &self,
        py: Python<'_>,
        text: &str,
        source: &str,
        parent_id: Option<&str>,
    ) -> (String, Vec<(String, usize, String)>) {
        py.allow_threads(|| self.chunk_text_records_core(text, source, parent_id))
    }

    fn chunk_batch(
        &self,
        py: Python<'_>,
        items: Vec<(String, String, Option<String>)>,
    ) -> Vec<(String, Vec<(String, usize, String)>)> {
        py.allow_threads(|| {
            if items.len() >= 16 {
                items
                    .par_iter()
                    .map(|(text, source, pid)| {
                        self.chunk_text_records_core(text, source, pid.as_deref())
                    })
                    .collect()
            } else {
                items
                    .iter()
                    .map(|(text, source, pid)| {
                        self.chunk_text_records_core(text, source, pid.as_deref())
                    })
                    .collect()
            }
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_sentence_separator_start_attachment_parity() {
        let c = TurboChunker::new_core(30, 5, None, KeepSeparator::Start, true).unwrap();
        let out = c.split_text_core("Hello world. How are you? I am fine! Thanks a lot.");
        assert_eq!(
            out,
            vec!["Hello world", ". How are you", "? I am fine! Thanks a lot."]
        );
    }

    #[test]
    fn test_paragraph_splitting_parity() {
        let c = TurboChunker::new_core(30, 5, None, KeepSeparator::Start, true).unwrap();
        let out = c.split_text_core(
            "Paragraph one is short.\n\nParagraph two is much longer than thirty characters here.",
        );
        assert_eq!(
            out,
            vec![
                "Paragraph one is short.",
                "Paragraph two is much longer",
                "than thirty characters here."
            ]
        );
    }

    #[test]
    fn test_unicode_scalar_length_parity() {
        let c = TurboChunker::new_core(30, 5, None, KeepSeparator::Start, true).unwrap();
        let input = "🚀✨".repeat(20);
        let out = c.split_text_core(&input);
        assert_eq!(out.len(), 2);
        assert_eq!(out[0], "🚀✨".repeat(15));
        assert_eq!(out[1], format!("✨{}", "🚀✨".repeat(7)));
    }

    #[test]
    fn test_sha256_deterministic_chunk_ids() {
        let c = TurboChunker::new_core(280, 30, None, KeepSeparator::Start, true).unwrap();
        let (doc_id, recs) = c.chunk_text_records_core("  hello world  ", "doc", None);
        assert_eq!(doc_id, sha256_prefix_core("hello world", 12));
        assert_eq!(recs.len(), 1);
        assert_eq!(recs[0].0, "hello world");
        assert_eq!(recs[0].1, 0);
        assert_eq!(recs[0].2, sha256_prefix_core(&format!("doc:{doc_id}:0"), 16));
    }
}
