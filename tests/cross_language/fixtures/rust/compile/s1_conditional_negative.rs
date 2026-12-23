pub fn probe(take: bool) -> usize {
    let x = String::from("owned");
    let selected = if take { Some(x) } else { None };
    let _ = selected;
    x.len()
}
