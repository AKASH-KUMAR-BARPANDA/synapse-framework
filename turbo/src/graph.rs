use crate::chunker::py_strip;
use pyo3::prelude::*;
use regex::Regex;
use std::collections::{HashMap, HashSet, VecDeque};
use std::sync::OnceLock;

fn lower_term_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"\b[a-zA-Z0-9_.@-]+\b").expect("valid lower term regex"))
}

fn cap_term_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"\b[A-Z][a-zA-Z0-9_.@-]+\b").expect("valid cap term regex"))
}

/// Exact parity with `BaseGraphStore.extract_query_terms(query)`.
pub fn extract_query_terms_core(query: &str) -> Vec<String> {
    let q = py_strip(query);
    if q.is_empty() {
        return Vec::new();
    }
    let q_lower = q.to_lowercase();
    let tokens: Vec<&str> = lower_term_regex()
        .find_iter(&q_lower)
        .map(|m| m.as_str())
        .collect();

    let mut terms = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();

    for n_gram_size in 1..=3 {
        if tokens.len() < n_gram_size {
            continue;
        }
        for i in 0..=(tokens.len() - n_gram_size) {
            let gram = tokens[i..i + n_gram_size].join(" ");
            if seen.insert(gram.clone()) {
                terms.push(gram);
            }
        }
    }

    for m in cap_term_regex().find_iter(q) {
        let s = m.as_str();
        if !seen.contains(s) {
            seen.insert(s.to_string());
            terms.push(s.to_string());
        }
    }

    terms
}

#[pyfunction]
pub fn extract_query_terms(query: &str) -> Vec<String> {
    extract_query_terms_core(query)
}

#[derive(Clone, Debug)]
struct EdgeRec {
    source: usize,
    target: usize,
    relation: String,
}

#[pyclass(module = "synapse_turbo")]
pub struct TurboGraph {
    node_names: Vec<String>,
    node_types: Vec<String>,
    node_colors: Vec<String>,
    name_to_id: HashMap<String, usize>,
    lower_to_id: HashMap<String, usize>,
    out_edges: Vec<Vec<usize>>,
    in_edges: Vec<Vec<usize>>,
    edges: Vec<EdgeRec>,
    edge_map: HashMap<(usize, usize), usize>,
}

impl TurboGraph {
    pub fn new_core() -> Self {
        Self {
            node_names: Vec::new(),
            node_types: Vec::new(),
            node_colors: Vec::new(),
            name_to_id: HashMap::new(),
            lower_to_id: HashMap::new(),
            out_edges: Vec::new(),
            in_edges: Vec::new(),
            edges: Vec::new(),
            edge_map: HashMap::new(),
        }
    }

    pub fn add_node_core(&mut self, name: &str, entity_type: &str, color: Option<&str>) -> Option<usize> {
        let clean = py_strip(name);
        if clean.is_empty() {
            return None;
        }
        let id = if let Some(&existing) = self.name_to_id.get(clean) {
            if entity_type != "Default" || self.node_types[existing] == "Default" {
                self.node_types[existing] = entity_type.to_string();
            }
            if let Some(c) = color {
                self.node_colors[existing] = c.to_string();
            }
            existing
        } else {
            let new_id = self.node_names.len();
            self.node_names.push(clean.to_string());
            self.node_types.push(entity_type.to_string());
            self.node_colors.push(color.unwrap_or("#71717a").to_string());
            self.out_edges.push(Vec::new());
            self.in_edges.push(Vec::new());
            self.name_to_id.insert(clean.to_string(), new_id);
            new_id
        };
        self.lower_to_id.entry(clean.to_lowercase()).or_insert(id);
        Some(id)
    }

    pub fn load_directed_core(
        &mut self,
        nodes: Vec<(String, String, String)>,
        out_edges: Vec<(usize, String, usize)>,
        in_edges: Vec<(usize, usize)>,
    ) -> Result<(), String> {
        self.clear_core();
        let n = nodes.len();
        self.node_names.reserve(n);
        self.node_types.reserve(n);
        self.node_colors.reserve(n);
        self.out_edges.resize_with(n, Vec::new);
        self.in_edges.resize_with(n, Vec::new);

        for (id, (name, ntype, color)) in nodes.into_iter().enumerate() {
            self.lower_to_id.entry(name.to_lowercase()).or_insert(id);
            self.name_to_id.insert(name.clone(), id);
            self.node_names.push(name);
            self.node_types.push(ntype);
            self.node_colors.push(color);
        }

        self.edges.reserve(out_edges.len());
        for (u, rel, v) in out_edges {
            if u >= n || v >= n {
                self.clear_core();
                return Err(format!("out_edge node index out of bounds: ({u}, {v}) for {n} nodes"));
            }
            if let Some(&eid) = self.edge_map.get(&(u, v)) {
                self.edges[eid].relation = rel;
            } else {
                let eid = self.edges.len();
                self.edges.push(EdgeRec {
                    source: u,
                    target: v,
                    relation: rel,
                });
                self.edge_map.insert((u, v), eid);
                self.out_edges[u].push(eid);
            }
        }

        let mut seen_in = vec![false; self.edges.len()];
        let mut in_count = 0usize;
        for (u, v) in in_edges {
            if u >= n || v >= n {
                self.clear_core();
                return Err(format!("in_edge node index out of bounds: ({u}, {v}) for {n} nodes"));
            }
            let Some(&eid) = self.edge_map.get(&(u, v)) else {
                self.clear_core();
                return Err(format!("in_edge ({u}, {v}) missing from out_edges"));
            };
            if seen_in[eid] {
                self.clear_core();
                return Err(format!("duplicate in_edge ({u}, {v})"));
            }
            seen_in[eid] = true;
            in_count += 1;
            self.in_edges[v].push(eid);
        }

        if in_count != self.edges.len() {
            self.clear_core();
            return Err(format!(
                "in_edges count ({in_count}) does not match out_edges count ({})",
                self.edges.len()
            ));
        }

        Ok(())
    }

    pub fn add_edge_core(
        &mut self,
        source: &str,
        relation: &str,
        target: &str,
        source_type: &str,
        target_type: &str,
        source_color: Option<&str>,
        target_color: Option<&str>,
    ) {
        let s = py_strip(source);
        let t = py_strip(target);
        if s.is_empty() || t.is_empty() {
            return;
        }
        let r = py_strip(relation).to_uppercase().replace(' ', "_");
        let u = self.add_node_core(s, source_type, source_color).expect("non-empty s");
        let v = self.add_node_core(t, target_type, target_color).expect("non-empty t");

        if let Some(&eid) = self.edge_map.get(&(u, v)) {
            self.edges[eid].relation = r;
        } else {
            let eid = self.edges.len();
            self.edges.push(EdgeRec {
                source: u,
                target: v,
                relation: r,
            });
            self.edge_map.insert((u, v), eid);
            self.out_edges[u].push(eid);
            self.in_edges[v].push(eid);
        }
    }

    pub fn clear_core(&mut self) {
        self.node_names.clear();
        self.node_types.clear();
        self.node_colors.clear();
        self.name_to_id.clear();
        self.lower_to_id.clear();
        self.out_edges.clear();
        self.in_edges.clear();
        self.edges.clear();
        self.edge_map.clear();
    }

    #[inline]
    fn resolve_node_id(&self, entity: &str) -> Option<usize> {
        let clean = py_strip(entity);
        if clean.is_empty() {
            return None;
        }
        if let Some(&id) = self.name_to_id.get(clean) {
            return Some(id);
        }
        self.lower_to_id.get(&clean.to_lowercase()).copied()
    }

    pub fn match_entities_core(&self, query: &str) -> Vec<String> {
        let mut candidates = Vec::new();
        let mut seen: HashSet<usize> = HashSet::new();
        for term in extract_query_terms_core(query) {
            let resolved = self
                .name_to_id
                .get(&term)
                .copied()
                .or_else(|| self.lower_to_id.get(&term.to_lowercase()).copied());
            if let Some(id) = resolved {
                if seen.insert(id) {
                    candidates.push(self.node_names[id].clone());
                }
            }
        }
        candidates
    }

    pub fn find_relation_for_core(&self, entity: &str) -> Vec<String> {
        let Some(u) = self.resolve_node_id(entity) else {
            return Vec::new();
        };
        let mut facts = Vec::with_capacity(self.out_edges[u].len() + self.in_edges[u].len());
        let u_name = &self.node_names[u];
        for &eid in &self.out_edges[u] {
            let e = &self.edges[eid];
            facts.push(format!("{} -> {} -> {}", u_name, e.relation, self.node_names[e.target]));
        }
        for &eid in &self.in_edges[u] {
            let e = &self.edges[eid];
            facts.push(format!("{} -> {} -> {}", self.node_names[e.source], e.relation, u_name));
        }
        facts
    }

    pub fn find_neighborhood_core(&self, entity: &str, max_hops: isize, max_facts: isize) -> Vec<String> {
        if max_hops < 1 || max_facts < 1 {
            return Vec::new();
        }
        let Some(start) = self.resolve_node_id(entity) else {
            return Vec::new();
        };
        let max_hops_u = max_hops as usize;
        let max_facts_u = max_facts as usize;

        let mut visited: HashSet<usize> = HashSet::new();
        visited.insert(start);
        let mut queue: VecDeque<(usize, usize)> = VecDeque::new();
        queue.push_back((start, 0));

        let mut facts = Vec::new();
        let mut seen_eids: HashSet<usize> = HashSet::new();

        while let Some((current, depth)) = queue.pop_front() {
            if depth >= max_hops_u {
                continue;
            }
            let cur_name = &self.node_names[current];

            for &eid in &self.out_edges[current] {
                let e = &self.edges[eid];
                let neighbor = e.target;
                if seen_eids.insert(eid) {
                    facts.push(format!("{} -> {} -> {}", cur_name, e.relation, self.node_names[neighbor]));
                    if facts.len() >= max_facts_u {
                        return facts;
                    }
                }
                if visited.insert(neighbor) && depth + 1 < max_hops_u {
                    queue.push_back((neighbor, depth + 1));
                }
            }

            for &eid in &self.in_edges[current] {
                let e = &self.edges[eid];
                let neighbor = e.source;
                if seen_eids.insert(eid) {
                    facts.push(format!("{} -> {} -> {}", self.node_names[neighbor], e.relation, cur_name));
                    if facts.len() >= max_facts_u {
                        return facts;
                    }
                }
                if visited.insert(neighbor) && depth + 1 < max_hops_u {
                    queue.push_back((neighbor, depth + 1));
                }
            }
        }

        facts
    }

    pub fn get_3d_payload_data_core(
        &self,
    ) -> (Vec<(String, String, String, usize, f64)>, Vec<(String, String, String)>) {
        let mut nodes = Vec::with_capacity(self.node_names.len());
        for id in 0..self.node_names.len() {
            let degree = self.out_edges[id].len() + self.in_edges[id].len();
            let val = (degree as f64 * 2.2).clamp(3.5, 14.0);
            nodes.push((
                self.node_names[id].clone(),
                self.node_types[id].clone(),
                self.node_colors[id].clone(),
                degree,
                val,
            ));
        }

        let mut links = Vec::with_capacity(self.edges.len());
        for u in 0..self.node_names.len() {
            for &eid in &self.out_edges[u] {
                let e = &self.edges[eid];
                links.push((
                    self.node_names[e.source].clone(),
                    self.node_names[e.target].clone(),
                    e.relation.clone(),
                ));
            }
        }
        (nodes, links)
    }
}

#[pymethods]
impl TurboGraph {
    #[new]
    fn new() -> Self {
        Self::new_core()
    }

    #[pyo3(signature = (name, entity_type="Default", color=None))]
    fn add_node(&mut self, name: &str, entity_type: &str, color: Option<&str>) {
        self.add_node_core(name, entity_type, color);
    }

    #[pyo3(signature = (source, relation, target, source_type="Default", target_type="Default", source_color=None, target_color=None))]
    fn add_edge(
        &mut self,
        source: &str,
        relation: &str,
        target: &str,
        source_type: &str,
        target_type: &str,
        source_color: Option<&str>,
        target_color: Option<&str>,
    ) {
        self.add_edge_core(source, relation, target, source_type, target_type, source_color, target_color);
    }

    fn add_edges_batch(&mut self, edges: Vec<(String, String, String)>) {
        for (s, r, t) in edges {
            self.add_edge_core(&s, &r, &t, "Default", "Default", None, None);
        }
    }

    fn load_directed(
        &mut self,
        py: Python<'_>,
        nodes: Vec<(String, String, String)>,
        out_edges: Vec<(usize, String, usize)>,
        in_edges: Vec<(usize, usize)>,
    ) -> PyResult<()> {
        py.allow_threads(|| self.load_directed_core(nodes, out_edges, in_edges))
            .map_err(pyo3::exceptions::PyValueError::new_err)
    }

    fn clear(&mut self) {
        self.clear_core();
    }

    fn node_count(&self) -> usize {
        self.node_names.len()
    }

    fn edge_count(&self) -> usize {
        self.edges.len()
    }

    fn __len__(&self) -> usize {
        self.node_names.len()
    }

    fn resolve_node(&self, entity: &str) -> Option<String> {
        self.resolve_node_id(entity)
            .map(|id| self.node_names[id].clone())
    }

    fn match_entities(&self, py: Python<'_>, query: &str) -> Vec<String> {
        py.allow_threads(|| self.match_entities_core(query))
    }

    fn find_relation_for(&self, entity: &str) -> Vec<String> {
        self.find_relation_for_core(entity)
    }

    #[pyo3(signature = (entity, max_hops=2, max_facts=30))]
    fn find_neighborhood(
        &self,
        py: Python<'_>,
        entity: &str,
        max_hops: isize,
        max_facts: isize,
    ) -> Vec<String> {
        py.allow_threads(|| self.find_neighborhood_core(entity, max_hops, max_facts))
    }

    fn get_3d_payload_data(
        &self,
        py: Python<'_>,
    ) -> (Vec<(String, String, String, usize, f64)>, Vec<(String, String, String)>) {
        py.allow_threads(|| self.get_3d_payload_data_core())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_extract_query_terms_parity() {
        let terms = extract_query_terms_core("@alice on v0.2.7");
        assert!(terms.contains(&"alice".to_string()));
        assert!(terms.contains(&"v0.2.7".to_string()));
        assert!(!terms.contains(&"@alice".to_string()));

        let terms2 = extract_query_terms_core("What does Alice oversee in CoreInfra?");
        assert!(terms2.contains(&"alice".to_string()));
        assert!(terms2.contains(&"Alice".to_string()));
        assert!(terms2.contains(&"CoreInfra".to_string()));
    }

    #[test]
    fn test_multihop_bfs_and_cap() {
        let mut g = TurboGraph::new_core();
        g.add_edge_core("Alice", "DIRECTS", "CoreInfra", "Default", "Default", Some("#1"), Some("#1"));
        g.add_edge_core("CoreInfra", "OWNS", "AuthService", "Default", "Default", Some("#1"), Some("#1"));
        g.add_edge_core("AuthService", "USES", "RedisCache", "Default", "Default", Some("#1"), Some("#1"));

        assert_eq!(
            g.find_neighborhood_core("alice", 1, 30),
            vec!["Alice -> DIRECTS -> CoreInfra"]
        );
        assert_eq!(
            g.find_neighborhood_core("alice", 2, 30),
            vec![
                "Alice -> DIRECTS -> CoreInfra",
                "CoreInfra -> OWNS -> AuthService"
            ]
        );
        assert_eq!(
            g.find_neighborhood_core("Alice", 3, 30),
            vec![
                "Alice -> DIRECTS -> CoreInfra",
                "CoreInfra -> OWNS -> AuthService",
                "AuthService -> USES -> RedisCache"
            ]
        );
        assert_eq!(g.find_neighborhood_core("Alice", 4, 2).len(), 2);
    }

    #[test]
    fn test_digraph_edge_update_preserves_order_and_self_loop_degree() {
        let mut g = TurboGraph::new_core();
        g.add_node_core("A", "Person", Some("#818cf8"));
        g.add_edge_core("A", "FIRST", "B", "Default", "Default", None, None);
        g.add_edge_core("A", "SECOND", "B", "Default", "Default", None, None);
        g.add_edge_core("A", "SELF", "A", "Default", "Default", None, None);

        let rels = g.find_relation_for_core("a");
        assert_eq!(
            rels,
            vec![
                "A -> SECOND -> B",
                "A -> SELF -> A",
                "A -> SELF -> A"
            ]
        );
        // find_neighborhood deduplicates self-loop fact string
        let hood = g.find_neighborhood_core("a", 1, 30);
        assert_eq!(hood, vec!["A -> SECOND -> B", "A -> SELF -> A"]);

        let (nodes, links) = g.get_3d_payload_data_core();
        assert_eq!(links.len(), 2);
        // NetworkX DiGraph.degree('A') = out(2) + in(1) = 3, and type/color preserved!
        let a_node = nodes.iter().find(|n| n.0 == "A").unwrap();
        assert_eq!(a_node.1, "Person");
        assert_eq!(a_node.2, "#818cf8");
        assert_eq!(a_node.3, 3);
    }

    #[test]
    fn test_hub_z_a_in_edges_order_incremental_and_load_directed() {
        let mut inc = TurboGraph::new_core();
        inc.add_edge_core("Hub", "OUT", "A", "Default", "Default", None, None);
        inc.add_edge_core("Z", "IN", "Hub", "Default", "Default", None, None);
        inc.add_edge_core("A", "IN", "Hub", "Default", "Default", None, None);

        assert_eq!(
            inc.find_relation_for_core("Hub"),
            vec![
                "Hub -> OUT -> A",
                "Z -> IN -> Hub",
                "A -> IN -> Hub",
            ]
        );
        assert_eq!(
            inc.find_neighborhood_core("Hub", 1, 2),
            vec!["Hub -> OUT -> A", "Z -> IN -> Hub"]
        );
        // 3D links follow node-insertion order for source, then out_edges order
        let (_, inc_links) = inc.get_3d_payload_data_core();
        assert_eq!(
            inc_links,
            vec![
                ("Hub".to_string(), "A".to_string(), "OUT".to_string()),
                ("A".to_string(), "Hub".to_string(), "IN".to_string()),
                ("Z".to_string(), "Hub".to_string(), "IN".to_string()),
            ]
        );

        let mut loaded = TurboGraph::new_core();
        loaded
            .load_directed_core(
                vec![
                    ("Hub".into(), "Default".into(), "#71717a".into()),
                    ("A".into(), "Default".into(), "#71717a".into()),
                    ("Z".into(), "Default".into(), "#71717a".into()),
                ],
                vec![
                    (0, "OUT".into(), 1),
                    (1, "IN".into(), 0),
                    (2, "IN".into(), 0),
                ],
                vec![(2, 0), (1, 0), (0, 1)],
            )
            .expect("valid directed graph");

        assert_eq!(
            loaded.find_relation_for_core("Hub"),
            vec![
                "Hub -> OUT -> A",
                "Z -> IN -> Hub",
                "A -> IN -> Hub",
            ]
        );
        assert_eq!(
            loaded.find_neighborhood_core("Hub", 1, 2),
            vec!["Hub -> OUT -> A", "Z -> IN -> Hub"]
        );
    }

    #[test]
    fn test_case_collision_first_inserted_wins_and_raw_relations() {
        let mut g = TurboGraph::new_core();
        g.add_node_core("Alice", "Person", None);
        g.add_node_core("ALICE", "Person", None);
        assert_eq!(g.resolve_node_id("alice").map(|id| g.node_names[id].as_str()), Some("Alice"));
        assert_eq!(g.resolve_node_id("ALICE").map(|id| g.node_names[id].as_str()), Some("ALICE"));

        let mut loaded = TurboGraph::new_core();
        loaded
            .load_directed_core(
                vec![
                    ("Alice".into(), "Person".into(), "#818cf8".into()),
                    ("ALICE".into(), "Person".into(), "#818cf8".into()),
                ],
                vec![(0, "works with".into(), 1)],
                vec![(0, 1)],
            )
            .expect("valid load");
        assert_eq!(loaded.find_relation_for_core("alice"), vec!["Alice -> works with -> ALICE"]);
        assert!(loaded.load_directed_core(vec![], vec![(0, "X".into(), 0)], vec![]).is_err());
        assert!(loaded.load_directed_core(
            vec![("A".into(), "Default".into(), "#000".into())],
            vec![(0, "SELF".into(), 0)],
            vec![],
        ).is_err());
    }
}
