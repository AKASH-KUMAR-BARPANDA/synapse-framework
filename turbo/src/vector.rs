use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyList, PyTuple};
use rayon::prelude::*;
use std::cmp::Ordering;
use std::collections::{BinaryHeap, HashMap, HashSet};

#[inline]
pub(crate) fn dot_f64(a: &[f64], b: &[f64]) -> f64 {
    let n = a.len().min(b.len());
    let a = &a[..n];
    let b = &b[..n];

    let mut s0 = 0.0_f64;
    let mut s1 = 0.0_f64;
    let mut s2 = 0.0_f64;
    let mut s3 = 0.0_f64;

    let mut i = 0;
    let limit = n & !3;
    while i < limit {
        s0 += a[i] * b[i];
        s1 += a[i + 1] * b[i + 1];
        s2 += a[i + 2] * b[i + 2];
        s3 += a[i + 3] * b[i + 3];
        i += 4;
    }
    let mut tail = 0.0_f64;
    while i < n {
        tail += a[i] * b[i];
        i += 1;
    }
    (s0 + s1) + (s2 + s3) + tail
}

#[inline]
pub(crate) fn norm_f64(a: &[f64]) -> f64 {
    dot_f64(a, a).sqrt()
}

#[inline]
fn normalize_score(score: f64) -> f64 {
    if score.is_nan() {
        f64::NEG_INFINITY
    } else if score == 0.0 {
        0.0
    } else {
        score
    }
}

#[derive(Copy, Clone, Debug)]
struct ScoredSlot {
    score: f64,
    seq: u64,
    slot: usize,
}

impl ScoredSlot {
    #[inline]
    fn new(score: f64, seq: u64, slot: usize) -> Self {
        Self {
            score: normalize_score(score),
            seq,
            slot,
        }
    }
}

impl PartialEq for ScoredSlot {
    fn eq(&self, other: &Self) -> bool {
        self.score.total_cmp(&other.score) == Ordering::Equal && self.seq == other.seq
    }
}

impl Eq for ScoredSlot {}

/// Ordering places the *worst* candidate in the top-k at `BinaryHeap::peek()`:
/// lower score is Greater (worse), and on equal scores a larger `seq` (later insertion) is Greater (worse).
impl Ord for ScoredSlot {
    #[inline]
    fn cmp(&self, other: &Self) -> Ordering {
        self.score
            .total_cmp(&other.score)
            .reverse()
            .then_with(|| self.seq.cmp(&other.seq))
    }
}

impl PartialOrd for ScoredSlot {
    #[inline]
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

#[inline]
fn push_top_k(heap: &mut BinaryHeap<ScoredSlot>, cand: ScoredSlot, k: usize) {
    if heap.len() < k {
        heap.push(cand);
    } else if let Some(&worst) = heap.peek() {
        if cand < worst {
            heap.pop();
            heap.push(cand);
        }
    }
}

fn extract_f64_vec(_py: Python<'_>, obj: &Bound<'_, PyAny>) -> PyResult<Vec<f64>> {
    if let Ok(list) = obj.downcast::<PyList>() {
        let mut out = Vec::with_capacity(list.len());
        for item in list.iter() {
            out.push(item.extract::<f64>()?);
        }
        return Ok(out);
    }
    if let Ok(tup) = obj.downcast::<PyTuple>() {
        let mut out = Vec::with_capacity(tup.len());
        for item in tup.iter() {
            out.push(item.extract::<f64>()?);
        }
        return Ok(out);
    }
    if obj.hasattr("tolist")? {
        let converted = obj.call_method0("tolist")?;
        if let Ok(list) = converted.downcast::<PyList>() {
            let mut out = Vec::with_capacity(list.len());
            for item in list.iter() {
                out.push(item.extract::<f64>()?);
            }
            return Ok(out);
        }
    }
    obj.extract::<Vec<f64>>()
}

fn extract_f64_matrix(py: Python<'_>, obj: &Bound<'_, PyAny>) -> PyResult<(Vec<f64>, usize, usize)> {
    let converted_holder;
    let seq: &Bound<'_, PyAny> = if obj.downcast::<PyList>().is_ok() || obj.downcast::<PyTuple>().is_ok() {
        obj
    } else if obj.hasattr("tolist")? {
        converted_holder = obj.call_method0("tolist")?;
        &converted_holder
    } else {
        obj
    };

    let iter = seq.try_iter()?;
    let mut flat = Vec::new();
    let mut rows = 0usize;
    let mut cols: Option<usize> = None;
    for item_res in iter {
        let item = item_res?;
        let row = extract_f64_vec(py, &item)?;
        match cols {
            None => cols = Some(row.len()),
            Some(c) if c != row.len() => {
                return Err(PyValueError::new_err(format!(
                    "Inconsistent vector dimension: expected {c}, got {}",
                    row.len()
                )));
            }
            _ => {}
        }
        flat.extend_from_slice(&row);
        rows += 1;
    }
    Ok((flat, rows, cols.unwrap_or(0)))
}

#[pyclass(module = "synapse_turbo")]
pub struct TurboVectorIndex {
    dim: Option<usize>,
    data: Vec<f64>,
    norms: Vec<f64>,
    seqs: Vec<u64>,
    ids: Vec<String>,
    alive: Vec<bool>,
    id_to_slot: HashMap<String, usize>,
    next_seq: u64,
    active_count: usize,
}

impl TurboVectorIndex {
    pub fn new_core(dim: Option<usize>) -> Self {
        Self {
            dim,
            data: Vec::new(),
            norms: Vec::new(),
            seqs: Vec::new(),
            ids: Vec::new(),
            alive: Vec::new(),
            id_to_slot: HashMap::new(),
            next_seq: 0,
            active_count: 0,
        }
    }

    pub fn upsert_core(&mut self, doc_id: String, vector: &[f64]) -> Result<usize, String> {
        let d = match self.dim {
            Some(existing) => {
                if vector.len() != existing {
                    return Err(format!(
                        "Vector dimension mismatch: expected {existing}, got {}",
                        vector.len()
                    ));
                }
                existing
            }
            None => {
                self.dim = Some(vector.len());
                vector.len()
            }
        };

        let raw_norm = norm_f64(vector);
        let vec_norm = if raw_norm.is_finite() { raw_norm } else { 0.0 };

        if let Some(&slot) = self.id_to_slot.get(&doc_id) {
            if d > 0 {
                let start = slot * d;
                self.data[start..start + d].copy_from_slice(vector);
            }
            self.norms[slot] = vec_norm;
            return Ok(slot);
        }

        let slot = self.ids.len();
        if d > 0 {
            self.data.extend_from_slice(vector);
        }
        self.norms.push(vec_norm);
        self.seqs.push(self.next_seq);
        self.next_seq += 1;
        self.ids.push(doc_id.clone());
        self.alive.push(true);
        self.id_to_slot.insert(doc_id, slot);
        self.active_count += 1;
        Ok(slot)
    }

    pub fn delete_core(&mut self, ids: &[String]) -> usize {
        let mut deleted = 0usize;
        for id in ids {
            if let Some(slot) = self.id_to_slot.remove(id) {
                if self.alive[slot] {
                    self.alive[slot] = false;
                    self.active_count -= 1;
                    deleted += 1;
                }
            }
        }
        // Keep existing slot indices immutable until completely empty so caller slot maps stay valid.
        if self.active_count == 0 {
            self.clear_core();
        }
        deleted
    }

    pub fn clear_core(&mut self) {
        self.dim = None;
        self.data.clear();
        self.norms.clear();
        self.seqs.clear();
        self.ids.clear();
        self.alive.clear();
        self.id_to_slot.clear();
        self.next_seq = 0;
        self.active_count = 0;
    }

    #[inline]
    fn score_slot(&self, slot: usize, q_vec: &[f64], q_norm: f64, d: usize) -> f64 {
        let v_norm = self.norms[slot];
        if v_norm == 0.0 || !v_norm.is_finite() {
            return 0.0;
        }
        let slice = &self.data[slot * d..(slot + 1) * d];
        let dot = dot_f64(q_vec, slice);
        let score = dot / (q_norm * v_norm);
        if score.is_finite() {
            score
        } else {
            0.0
        }
    }

    pub fn search_slots_core(
        &self,
        q_vec: &[f64],
        k: isize,
        allowed_slots: Option<&[usize]>,
    ) -> Result<Vec<(String, f64)>, String> {
        if k <= 0 || self.active_count == 0 {
            return Ok(Vec::new());
        }
        let d = match self.dim {
            Some(d) => d,
            None => return Ok(Vec::new()),
        };
        if q_vec.len() != d {
            return Err(format!(
                "Query vector dimension mismatch: expected {d}, got {}",
                q_vec.len()
            ));
        }

        let q_norm = norm_f64(q_vec);
        if q_norm == 0.0 || !q_norm.is_finite() || d == 0 {
            return Ok(Vec::new());
        }

        let top_k = (k as usize).min(self.active_count);

        let winners: Vec<ScoredSlot> = if let Some(allowed) = allowed_slots {
            if allowed.is_empty() {
                return Ok(Vec::new());
            }
            let mut seen_slots = HashSet::with_capacity(allowed.len());
            let mut candidate_slots = Vec::with_capacity(allowed.len());
            for &slot in allowed {
                if slot < self.ids.len() && self.alive[slot] && seen_slots.insert(slot) {
                    candidate_slots.push(slot);
                }
            }
            if candidate_slots.is_empty() {
                return Ok(Vec::new());
            }
            let eff_k = top_k.min(candidate_slots.len());
            let mut heap = BinaryHeap::with_capacity(eff_k + 1);
            for slot in candidate_slots {
                let score = self.score_slot(slot, q_vec, q_norm, d);
                push_top_k(&mut heap, ScoredSlot::new(score, self.seqs[slot], slot), eff_k);
            }
            heap.into_sorted_vec()
        } else if self.active_count >= 1024 {
            let chunk_size = 512usize;
            let total_slots = self.ids.len();
            let local_heaps: Vec<BinaryHeap<ScoredSlot>> = (0..total_slots)
                .into_par_iter()
                .chunks(chunk_size)
                .map(|chunk| {
                    let mut local = BinaryHeap::with_capacity(top_k + 1);
                    for slot in chunk {
                        if !self.alive[slot] {
                            continue;
                        }
                        let score = self.score_slot(slot, q_vec, q_norm, d);
                        push_top_k(&mut local, ScoredSlot::new(score, self.seqs[slot], slot), top_k);
                    }
                    local
                })
                .collect();

            let mut merged = BinaryHeap::with_capacity(top_k + 1);
            for h in local_heaps {
                for item in h {
                    push_top_k(&mut merged, item, top_k);
                }
            }
            merged.into_sorted_vec()
        } else {
            let mut heap = BinaryHeap::with_capacity(top_k + 1);
            for slot in 0..self.ids.len() {
                if !self.alive[slot] {
                    continue;
                }
                let score = self.score_slot(slot, q_vec, q_norm, d);
                push_top_k(&mut heap, ScoredSlot::new(score, self.seqs[slot], slot), top_k);
            }
            heap.into_sorted_vec()
        };

        Ok(winners
            .into_iter()
            .map(|w| (self.ids[w.slot].clone(), w.score))
            .collect())
    }

    pub fn search_core(
        &self,
        q_vec: &[f64],
        k: isize,
        allowed_ids: Option<&[String]>,
    ) -> Result<Vec<(String, f64)>, String> {
        if let Some(ids) = allowed_ids {
            let mut slots = Vec::with_capacity(ids.len());
            for id in ids {
                if let Some(&slot) = self.id_to_slot.get(id) {
                    slots.push(slot);
                }
            }
            return self.search_slots_core(q_vec, k, Some(&slots));
        }
        self.search_slots_core(q_vec, k, None)
    }
}

#[pymethods]
impl TurboVectorIndex {
    #[new]
    #[pyo3(signature = (dim=None))]
    fn new(dim: Option<usize>) -> Self {
        Self::new_core(dim)
    }

    #[getter]
    fn dim(&self) -> Option<usize> {
        self.dim
    }

    fn __len__(&self) -> usize {
        self.active_count
    }

    fn __contains__(&self, doc_id: &str) -> bool {
        self.id_to_slot.contains_key(doc_id)
    }

    fn upsert(&mut self, py: Python<'_>, doc_id: String, vector: &Bound<'_, PyAny>) -> PyResult<usize> {
        let vec = extract_f64_vec(py, vector)?;
        self.upsert_core(doc_id, &vec).map_err(PyValueError::new_err)
    }

    fn upsert_batch(
        &mut self,
        py: Python<'_>,
        ids: Vec<String>,
        vectors: &Bound<'_, PyAny>,
    ) -> PyResult<Vec<usize>> {
        let (flat, rows, cols) = extract_f64_matrix(py, vectors)?;
        if ids.len() != rows {
            return Err(PyValueError::new_err(format!(
                "Length mismatch: {} ids vs {} vectors",
                ids.len(),
                rows
            )));
        }
        if rows == 0 {
            return Ok(Vec::new());
        }
        if let Some(existing) = self.dim {
            if cols != existing {
                return Err(PyValueError::new_err(format!(
                    "Vector dimension mismatch: expected {existing}, got {cols}"
                )));
            }
        }
        let mut out = Vec::with_capacity(rows);
        for (i, doc_id) in ids.into_iter().enumerate() {
            let slice = if cols == 0 {
                &[][..]
            } else {
                &flat[i * cols..(i + 1) * cols]
            };
            let slot = self.upsert_core(doc_id, slice).map_err(PyValueError::new_err)?;
            out.push(slot);
        }
        Ok(out)
    }

    fn delete(&mut self, ids: Vec<String>) -> usize {
        self.delete_core(&ids)
    }

    fn clear(&mut self) {
        self.clear_core();
    }

    #[pyo3(signature = (query_vec, k=4, allowed_ids=None, allowed_slots=None))]
    fn search(
        &self,
        py: Python<'_>,
        query_vec: &Bound<'_, PyAny>,
        k: isize,
        allowed_ids: Option<&Bound<'_, PyAny>>,
        allowed_slots: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Vec<(String, f64)>> {
        let q = extract_f64_vec(py, query_vec)?;
        let filter_obj = allowed_slots.or(allowed_ids);
        let parsed_slots: Option<Vec<usize>> = match filter_obj {
            None => None,
            Some(obj) => {
                if let Ok(slots) = obj.extract::<Vec<usize>>() {
                    Some(slots)
                } else {
                    let ids = obj.extract::<Vec<String>>()?;
                    let mut slots = Vec::with_capacity(ids.len());
                    for id in ids {
                        if let Some(&slot) = self.id_to_slot.get(&id) {
                            slots.push(slot);
                        }
                    }
                    Some(slots)
                }
            }
        };
        let allowed_ref = parsed_slots.as_deref();
        py.allow_threads(|| self.search_slots_core(&q, k, allowed_ref))
            .map_err(PyValueError::new_err)
    }
}

pub fn cosine_top_k_core(q_vec: &[f64], flat_vecs: &[f64], rows: usize, cols: usize, k: isize) -> Vec<(usize, f64)> {
    if k <= 0 || rows == 0 || cols == 0 {
        return Vec::new();
    }
    let q_norm = norm_f64(q_vec);
    if q_norm == 0.0 || !q_norm.is_finite() {
        return Vec::new();
    }
    let top_k = (k as usize).min(rows);

    let winners: Vec<ScoredSlot> = if rows >= 1024 {
        let local_heaps: Vec<BinaryHeap<ScoredSlot>> = (0..rows)
            .into_par_iter()
            .chunks(512)
            .map(|chunk| {
                let mut local = BinaryHeap::with_capacity(top_k + 1);
                for idx in chunk {
                    let row = &flat_vecs[idx * cols..(idx + 1) * cols];
                    let v_norm = norm_f64(row);
                    let score = if v_norm == 0.0 || !v_norm.is_finite() {
                        0.0
                    } else {
                        let s = dot_f64(q_vec, row) / (q_norm * v_norm);
                        if s.is_finite() { s } else { 0.0 }
                    };
                    push_top_k(&mut local, ScoredSlot::new(score, idx as u64, idx), top_k);
                }
                local
            })
            .collect();

        let mut merged = BinaryHeap::with_capacity(top_k + 1);
        for h in local_heaps {
            for item in h {
                push_top_k(&mut merged, item, top_k);
            }
        }
        merged.into_sorted_vec()
    } else {
        let mut heap = BinaryHeap::with_capacity(top_k + 1);
        for idx in 0..rows {
            let row = &flat_vecs[idx * cols..(idx + 1) * cols];
            let v_norm = norm_f64(row);
            let score = if v_norm == 0.0 || !v_norm.is_finite() {
                0.0
            } else {
                let s = dot_f64(q_vec, row) / (q_norm * v_norm);
                if s.is_finite() { s } else { 0.0 }
            };
            push_top_k(&mut heap, ScoredSlot::new(score, idx as u64, idx), top_k);
        }
        heap.into_sorted_vec()
    };

    winners.into_iter().map(|w| (w.slot, w.score)).collect()
}

#[pyfunction]
#[pyo3(signature = (query_vec, vectors, k=4))]
pub fn cosine_top_k(
    py: Python<'_>,
    query_vec: &Bound<'_, PyAny>,
    vectors: &Bound<'_, PyAny>,
    k: isize,
) -> PyResult<Vec<(usize, f64)>> {
    let q = extract_f64_vec(py, query_vec)?;
    let (flat, rows, cols) = extract_f64_matrix(py, vectors)?;
    if rows == 0 {
        return Ok(Vec::new());
    }
    if q.len() != cols {
        return Err(PyValueError::new_err(format!(
            "Vector dimension mismatch: query has {}, vectors have {}",
            q.len(),
            cols
        )));
    }
    Ok(py.allow_threads(|| cosine_top_k_core(&q, &flat, rows, cols, k)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_tie_breaking_preserves_insertion_order() {
        let mut idx = TurboVectorIndex::new_core(Some(2));
        idx.upsert_core("a".into(), &[1.0, 0.0]).unwrap();
        idx.upsert_core("b".into(), &[1.0, 0.0]).unwrap();
        idx.upsert_core("c".into(), &[1.0, 0.0]).unwrap();
        let res = idx.search_core(&[1.0, 0.0], 2, None).unwrap();
        assert_eq!(res.len(), 2);
        assert_eq!(res[0].0, "a");
        assert_eq!(res[1].0, "b");

        // Updating "a" in-place keeps its original insertion seq (0).
        idx.upsert_core("a".into(), &[0.999999, 0.0]).unwrap();
        let res2 = idx.search_core(&[1.0, 0.0], 2, None).unwrap();
        assert_eq!(res2[0].0, "a");
        assert_eq!(res2[1].0, "b");
    }

    #[test]
    fn test_zero_norm_and_nan_handling() {
        let mut idx = TurboVectorIndex::new_core(Some(3));
        idx.upsert_core("zero".into(), &[0.0, 0.0, 0.0]).unwrap();
        idx.upsert_core("good".into(), &[1.0, 0.0, 0.0]).unwrap();
        idx.upsert_core("nan".into(), &[f64::NAN, 1.0, 0.0]).unwrap();

        let res = idx.search_core(&[1.0, 0.0, 0.0], 3, None).unwrap();
        assert_eq!(res.len(), 3);
        assert_eq!(res[0].0, "good");
        assert!((res[0].1 - 1.0).abs() < 1e-12);
        assert_eq!(res[1].0, "zero");
        assert_eq!(res[1].1, 0.0);

        // Zero query norm returns empty.
        assert!(idx.search_core(&[0.0, 0.0, 0.0], 3, None).unwrap().is_empty());
        // k <= 0 returns empty.
        assert!(idx.search_core(&[1.0, 0.0, 0.0], 0, None).unwrap().is_empty());
    }

    #[test]
    fn test_delete_and_compaction() {
        let mut idx = TurboVectorIndex::new_core(Some(2));
        for i in 0..200 {
            idx.upsert_core(format!("d{i}"), &[1.0, i as f64]).unwrap();
        }
        let to_del: Vec<String> = (0..150).map(|i| format!("d{i}")).collect();
        assert_eq!(idx.delete_core(&to_del), 150);
        assert_eq!(idx.active_count, 50);

        let hits = idx.search_core(&[1.0, 199.0], 2, None).unwrap();
        assert_eq!(hits[0].0, "d199");
        assert_eq!(hits[1].0, "d198");
    }

    #[test]
    fn test_parallel_path_above_1024() {
        let mut idx = TurboVectorIndex::new_core(Some(4));
        for i in 0..1500 {
            let v = if i == 1234 {
                [1.0, 0.0, 0.0, 0.0]
            } else {
                [0.1, 0.9, 0.0, 0.0]
            };
            idx.upsert_core(format!("doc_{i}"), &v).unwrap();
        }
        let hits = idx.search_core(&[1.0, 0.0, 0.0, 0.0], 3, None).unwrap();
        assert_eq!(hits[0].0, "doc_1234");
        assert!((hits[0].1 - 1.0).abs() < 1e-12);
    }
}
