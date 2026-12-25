pub mod chunker;
pub mod graph;
pub mod rag;
pub mod vector;

use pyo3::prelude::*;

pub const TURBO_ABI_VERSION: u32 = 1;

#[pymodule]
fn synapse_turbo(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    m.add("TURBO_ABI_VERSION", TURBO_ABI_VERSION)?;
    m.add(
        "TURBO_FEATURES",
        vec!["vector", "chunker", "bm25", "rrf", "graph"],
    )?;

    m.add_class::<vector::TurboVectorIndex>()?;
    m.add_function(wrap_pyfunction!(vector::cosine_top_k, m)?)?;

    m.add_class::<chunker::TurboChunker>()?;
    m.add_function(wrap_pyfunction!(chunker::sha256_prefix, m)?)?;

    m.add_class::<rag::TurboBM25Index>()?;
    m.add_function(wrap_pyfunction!(rag::tokenize_lexical, m)?)?;
    m.add_function(wrap_pyfunction!(rag::bm25_scores, m)?)?;
    m.add_function(wrap_pyfunction!(rag::rrf_fuse_indices, m)?)?;

    m.add_class::<graph::TurboGraph>()?;
    m.add_function(wrap_pyfunction!(graph::extract_query_terms, m)?)?;

    Ok(())
}
