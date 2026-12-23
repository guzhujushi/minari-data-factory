pub fn probe(take: bool) -> usize {
    let x = String::from("owned");
    if take {
        let y = x;
        y.len()
    } else {
        x.len()
    }
}
