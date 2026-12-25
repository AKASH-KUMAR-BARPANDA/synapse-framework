use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use rayon::prelude::*;
use std::collections::HashMap;

#[inline]
fn is_ascii_alnum(b: u8) -> bool {
    matches!(b, b'a'..=b'z' | b'0'..=b'9')
}

/// Exact parity with Python:
/// `re.findall(r"[a-z0-9]+(?:[_-][a-z0-9]+)*", (text or "").lower())`
/// emitting each full match and, when '_' or '-' appears in the match, each non-empty sub-part.
pub fn tokenize_lexical_core(text: &str) -> Vec<String> {
    if text.is_empty() {
        return Vec::new();
    }
    let lowered_buf: String;
    let bytes: &[u8] = if text.is_ascii() {
        lowered_buf = text.to_ascii_lowercase();
        lowered_buf.as_bytes()
    } else {
        lowered_buf = text.to_lowercase();
        lowered_buf.as_bytes()
    };

    let mut tokens = Vec::new();
    let n = bytes.len();
    let mut i = 0usize;
    while i < n {
        if !is_ascii_alnum(bytes[i]) {
            i += 1;
            continue;
        }
        let start = i;
        let mut has_delim = false;
        while i < n {
            if is_ascii_alnum(bytes[i]) {
                i += 1;
            } else if (bytes[i] == b'_' || bytes[i] == b'-')
                && i + 1 < n
                && is_ascii_alnum(bytes[i + 1])
            {
                has_delim = true;
                i += 1;
            } else {
                break;
            }
        }
        let full = std::str::from_utf8(&bytes[start..i]).unwrap_or("");
        tokens.push(full.to_string());
        if has_delim {
            for part in full.split(['_', '-']) {
                if !part.is_empty() {
                    tokens.push(part.to_string());
                }
            }
        }
    }
    tokens
}

/// Scans `text` in a single pass, returning `(dl, counts_for_unique_query_tokens)`.
fn scan_doc_query_tf(text: &str, qt_map: &HashMap<&str, usize>, num_q: usize) -> (usize, Vec<u32>) {
    let mut counts = vec![0_u32; num_q];
    if text.is_empty() {
        return (0, counts);
    }

    let lowered_buf: String;
    let bytes: &[u8] = if text.is_ascii() {
        lowered_buf = text.to_ascii_lowercase();
        lowered_buf.as_bytes()
    } else {
        lowered_buf = text.to_lowercase();
        lowered_buf.as_bytes()
    };

    let mut dl = 0usize;
    let n = bytes.len();
    let mut i = 0usize;
    while i < n {
        if !is_ascii_alnum(bytes[i]) {
            i += 1;
            continue;
        }
        let start = i;
        let mut has_delim = false;
        while i < n {
            if is_ascii_alnum(bytes[i]) {
                i += 1;
            } else if (bytes[i] == b'_' || bytes[i] == b'-')
                && i + 1 < n
                && is_ascii_alnum(bytes[i + 1])
            {
                has_delim = true;
                i += 1;
            } else {
                break;
            }
        }
        let full = std::str::from_utf8(&bytes[start..i]).unwrap_or("");
        dl += 1;
        if let Some(&q_idx) = qt_map.get(full) {
            counts[q_idx] += 1;
        }
        if has_delim {
            for part in full.split(['_', '-']) {
                if !part.is_empty() {
                    dl += 1;
                    if let Some(&q_idx) = qt_map.get(part) {
                        counts[q_idx] += 1;
                    }
                }
            }
        }
    }
    (dl, counts)
}

#[pyfunction]
pub fn tokenize_lexical(text: &str) -> Vec<String> {
    tokenize_lexical_core(text)
}

pub fn bm25_scores_core(query: &str, texts: &[String], k1: f64, b: f64) -> Vec<f64> {
    let query_tokens = tokenize_lexical_core(query);
    let num_docs = texts.len();
    if query_tokens.is_empty() || num_docs == 0 {
        return vec![0.0; num_docs];
    }

    let mut unique_q: Vec<&str> = Vec::new();
    let mut qt_map: HashMap<&str, usize> = HashMap::new();
    let mut query_q_indices: Vec<usize> = Vec::with_capacity(query_tokens.len());
    for qt in &query_tokens {
        let q_idx = match qt_map.get(qt.as_str()) {
            Some(&idx) => idx,
            None => {
                let idx = unique_q.len();
                unique_q.push(qt.as_str());
                qt_map.insert(qt.as_str(), idx);
                idx
            }
        };
        query_q_indices.push(q_idx);
    }
    let num_q = unique_q.len();

    let doc_stats: Vec<(usize, Vec<u32>)> = if num_docs >= 64 {
        texts
            .par_iter()
            .map(|t| scan_doc_query_tf(t, &qt_map, num_q))
            .collect()
    } else {
        texts
            .iter()
            .map(|t| scan_doc_query_tf(t, &qt_map, num_q))
            .collect()
    };

    let total_dl: usize = doc_stats.iter().map(|(dl, _)| *dl).sum();
    let avgdl = (total_dl as f64) / (num_docs as f64);
    if avgdl == 0.0 {
        return vec![0.0; num_docs];
    }

    let mut df = vec![0usize; num_q];
    for (_, counts) in &doc_stats {
        for (q_idx, &cnt) in counts.iter().enumerate() {
            if cnt > 0 {
                df[q_idx] += 1;
            }
        }
    }

    let idf: Vec<f64> = df
        .iter()
        .map(|&d| {
            if d == 0 {
                0.0
            } else {
                (1.0 + (num_docs as f64 - d as f64 + 0.5) / (d as f64 + 0.5)).ln()
            }
        })
        .collect();

    let compute_doc = |(dl, counts): &(usize, Vec<u32>)| -> f64 {
        let dl_f = *dl as f64;
        let norm_factor = k1 * (1.0 - b + b * (dl_f / avgdl));
        let mut score = 0.0_f64;
        for &q_idx in &query_q_indices {
            let freq = counts[q_idx];
            if freq == 0 || df[q_idx] == 0 {
                continue;
            }
            let freq_f = freq as f64;
            let denom = freq_f + norm_factor;
            score += idf[q_idx] * (freq_f * (k1 + 1.0)) / denom;
        }
        score
    };

    if num_docs >= 256 {
        doc_stats.par_iter().map(compute_doc).collect()
    } else {
        doc_stats.iter().map(compute_doc).collect()
    }
}

#[pyfunction]
#[pyo3(signature = (query, texts, k1=1.5, b=0.75))]
pub fn bm25_scores(
    py: Python<'_>,
    query: &str,
    texts: Vec<String>,
    k1: f64,
    b: f64,
) -> Vec<f64> {
    py.allow_threads(|| bm25_scores_core(query, &texts, k1, b))
}

pub fn rrf_fuse_indices_core(
    query: &str,
    texts: &[String],
    dense_ranks: &[Option<usize>],
    k: isize,
    rrf_k: usize,
) -> Vec<usize> {
    if k <= 0 || texts.is_empty() {
        return Vec::new();
    }
    let bm25 = bm25_scores_core(query, texts, 1.5, 0.75);

    let mut bm25_nonzero: Vec<(usize, f64)> = bm25
        .iter()
        .enumerate()
        .filter_map(|(idx, &score)| if score > 0.0 { Some((idx, score)) } else { None })
        .collect();

    bm25_nonzero.sort_by(|a, b| {
        b.1.total_cmp(&a.1)
            .then_with(|| a.0.cmp(&b.0))
    });

    let mut bm25_rank_by_idx = vec![0usize; texts.len()];
    for (rank, (idx, _)) in bm25_nonzero.into_iter().enumerate() {
        bm25_rank_by_idx[idx] = rank + 1;
    }

    let rrf_k_f = rrf_k as f64;
    let mut fused: Vec<(f64, u8, usize)> = Vec::new();
    for idx in 0..texts.len() {
        let mut score = 0.0_f64;
        if let Some(d_rank) = dense_ranks[idx] {
            score += 1.0 / (rrf_k_f + d_rank as f64);
        }
        let b_rank = bm25_rank_by_idx[idx];
        let has_lexical = if b_rank > 0 {
            score += 1.0 / (rrf_k_f + b_rank as f64);
            1u8
        } else {
            0u8
        };
        if score > 0.0 {
            fused.push((score, has_lexical, idx));
        }
    }

    fused.sort_by(|a, b| {
        b.0.total_cmp(&a.0)
            .then_with(|| b.1.cmp(&a.1))
            .then_with(|| a.2.cmp(&b.2))
    });

    fused
        .into_iter()
        .take(k as usize)
        .map(|(_, _, idx)| idx)
        .collect()
}

#[pyfunction]
#[pyo3(signature = (query, texts, dense_ranks, k, rrf_k=60))]
pub fn rrf_fuse_indices(
    py: Python<'_>,
    query: &str,
    texts: Vec<String>,
    dense_ranks: Vec<Option<usize>>,
    k: isize,
    rrf_k: usize,
) -> PyResult<Vec<usize>> {
    if texts.len() != dense_ranks.len() {
        return Err(PyValueError::new_err(format!(
            "Length mismatch: {} texts vs {} dense_ranks",
            texts.len(),
            dense_ranks.len()
        )));
    }
    Ok(py.allow_threads(|| rrf_fuse_indices_core(query, &texts, &dense_ranks, k, rrf_k)))
}

struct DocEntry {
    dl: usize,
    tf: HashMap<String, u32>,
}

fn build_doc_entry(text: &str) -> DocEntry {
    let tokens = tokenize_lexical_core(text);
    let dl = tokens.len();
    let mut tf: HashMap<String, u32> = HashMap::with_capacity(dl.min(64));
    for tok in tokens {
        *tf.entry(tok).or_insert(0) += 1;
    }
    DocEntry { dl, tf }
}

#[pyclass(module = "synapse_turbo")]
pub struct TurboBM25Index {
    k1: f64,
    b: f64,
    entries: Vec<Option<DocEntry>>,
    id_to_slot: HashMap<String, usize>,
    active_count: usize,
}

impl TurboBM25Index {
    pub fn new_core(k1: f64, b: f64) -> Self {
        Self {
            k1,
            b,
            entries: Vec::new(),
            id_to_slot: HashMap::new(),
            active_count: 0,
        }
    }

    pub fn upsert_batch_core(&mut self, doc_ids: Vec<String>, texts: &[String]) {
        let parsed: Vec<DocEntry> = if texts.len() >= 32 {
            texts.par_iter().map(|t| build_doc_entry(t)).collect()
        } else {
            texts.iter().map(|t| build_doc_entry(t)).collect()
        };

        for (doc_id, entry) in doc_ids.into_iter().zip(parsed.into_iter()) {
            if let Some(&slot) = self.id_to_slot.get(&doc_id) {
                if self.entries[slot].is_none() {
                    self.active_count += 1;
                }
                self.entries[slot] = Some(entry);
            } else {
                let slot = self.entries.len();
                self.entries.push(Some(entry));
                self.id_to_slot.insert(doc_id, slot);
                self.active_count += 1;
            }
        }
    }

    pub fn delete_core(&mut self, doc_ids: &[String]) -> usize {
        let mut deleted = 0usize;
        for doc_id in doc_ids {
            if let Some(slot) = self.id_to_slot.remove(doc_id) {
                if self.entries[slot].is_some() {
                    self.entries[slot] = None;
                    self.active_count -= 1;
                    deleted += 1;
                }
            }
        }
        if self.active_count == 0 {
            self.clear_core();
        }
        deleted
    }

    pub fn clear_core(&mut self) {
        self.entries.clear();
        self.id_to_slot.clear();
        self.active_count = 0;
    }

    pub fn score_subset_core(&self, query: &str, doc_ids: &[String]) -> Vec<f64> {
        let query_tokens = tokenize_lexical_core(query);
        let num_docs = doc_ids.len();
        if query_tokens.is_empty() || num_docs == 0 {
            return vec![0.0; num_docs];
        }

        let mut unique_q: Vec<&str> = Vec::new();
        let mut qt_map: HashMap<&str, usize> = HashMap::new();
        let mut query_q_indices: Vec<usize> = Vec::with_capacity(query_tokens.len());
        for qt in &query_tokens {
            let q_idx = match qt_map.get(qt.as_str()) {
                Some(&idx) => idx,
                None => {
                    let idx = unique_q.len();
                    unique_q.push(qt.as_str());
                    qt_map.insert(qt.as_str(), idx);
                    idx
                }
            };
            query_q_indices.push(q_idx);
        }
        let num_q = unique_q.len();

        let mut total_dl = 0usize;
        let mut df = vec![0usize; num_q];
        let mut per_doc: Vec<(usize, Vec<u32>)> = Vec::with_capacity(num_docs);

        for doc_id in doc_ids {
            let mut counts = vec![0_u32; num_q];
            let mut dl = 0usize;
            if let Some(&slot) = self.id_to_slot.get(doc_id) {
                if let Some(entry) = &self.entries[slot] {
                    dl = entry.dl;
                    total_dl += dl;
                    for (q_idx, &qt) in unique_q.iter().enumerate() {
                        if let Some(&freq) = entry.tf.get(qt) {
                            if freq > 0 {
                                counts[q_idx] = freq;
                                df[q_idx] += 1;
                            }
                        }
                    }
                }
            }
            per_doc.push((dl, counts));
        }

        let avgdl = (total_dl as f64) / (num_docs as f64);
        if avgdl == 0.0 {
            return vec![0.0; num_docs];
        }

        let idf: Vec<f64> = df
            .iter()
            .map(|&d| {
                if d == 0 {
                    0.0
                } else {
                    (1.0 + (num_docs as f64 - d as f64 + 0.5) / (d as f64 + 0.5)).ln()
                }
            })
            .collect();

        per_doc
            .into_iter()
            .map(|(dl, counts)| {
                let norm_factor = self.k1 * (1.0 - self.b + self.b * (dl as f64 / avgdl));
                let mut score = 0.0_f64;
                for &q_idx in &query_q_indices {
                    let freq = counts[q_idx];
                    if freq == 0 || df[q_idx] == 0 {
                        continue;
                    }
                    let freq_f = freq as f64;
                    score += idf[q_idx] * (freq_f * (self.k1 + 1.0)) / (freq_f + norm_factor);
                }
                score
            })
            .collect()
    }
}

#[pymethods]
impl TurboBM25Index {
    #[new]
    #[pyo3(signature = (k1=1.5, b=0.75))]
    fn new(k1: f64, b: f64) -> Self {
        Self::new_core(k1, b)
    }

    fn __len__(&self) -> usize {
        self.active_count
    }

    fn upsert(&mut self, doc_id: String, text: String) {
        self.upsert_batch_core(vec![doc_id], &[text]);
    }

    fn upsert_batch(&mut self, py: Python<'_>, doc_ids: Vec<String>, texts: Vec<String>) -> PyResult<()> {
        if doc_ids.len() != texts.len() {
            return Err(PyValueError::new_err(format!(
                "Length mismatch: {} doc_ids vs {} texts",
                doc_ids.len(),
                texts.len()
            )));
        }
        py.allow_threads(|| self.upsert_batch_core(doc_ids, &texts));
        Ok(())
    }

    fn delete(&mut self, doc_ids: Vec<String>) -> usize {
        self.delete_core(&doc_ids)
    }

    fn clear(&mut self) {
        self.clear_core();
    }

    fn score_subset(&self, py: Python<'_>, query: &str, doc_ids: Vec<String>) -> Vec<f64> {
        py.allow_threads(|| self.score_subset_core(query, &doc_ids))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_tokenize_lexical_compound_parity() {
        assert_eq!(
            tokenize_lexical_core("ERR_409_CONFLICT foo-bar foo__bar @alice a@b.com"),
            vec![
                "err_409_conflict",
                "err",
                "409",
                "conflict",
                "foo-bar",
                "foo",
                "bar",
                "foo",
                "bar",
                "alice",
                "a",
                "b",
                "com"
            ]
        );
    }

    #[test]
    fn test_bm25_and_index_parity() {
        let docs = vec![
            "Decoy service overview note about general system health.".to_string(),
            "Incident postmortem: gateway failed with ERR_409_CONFLICT on token refresh.".to_string(),
            "Another general health note.".to_string(),
        ];
        let query = "Why did ERR_409_CONFLICT happen?";
        let s1 = bm25_scores_core(query, &docs, 1.5, 0.75);

        let mut idx = TurboBM25Index::new_core(1.5, 0.75);
        let ids = vec!["d0".into(), "d1".into(), "d2".into()];
        idx.upsert_batch_core(ids.clone(), &docs);
        let s2 = idx.score_subset_core(query, &ids);

        for (a, b) in s1.iter().zip(s2.iter()) {
            assert!((a - b).abs() < 1e-12);
        }
        assert!(s1[1] > s1[0] && s1[1] > s1[2]);
    }

    #[test]
    fn test_rrf_tie_break_parity() {
        let docs = vec![
            "alpha beta".to_string(),
            "alpha beta".to_string(),
            "gamma".to_string(),
        ];
        let dense = vec![None, None, Some(1)];
        let winners = rrf_fuse_indices_core("alpha", &docs, &dense, 3, 60);
        // doc 0 (bm25 rank 1 => 1/61, lex=1) > doc 2 (dense rank 1 => 1/61, lex=0) > doc 1 (bm25 rank 2 => 1/62)
        assert_eq!(winners, vec![0, 2, 1]);

        // Pure RRF tie-break by original insertion index when both dense & lexical are identical
        let tie_docs = vec!["alpha".to_string(), "alpha".to_string()];
        let tie_dense = vec![None, None];
        assert_eq!(
            rrf_fuse_indices_core("alpha", &tie_docs, &tie_dense, 2, 60),
            vec![0, 1]
        );
    }
}
