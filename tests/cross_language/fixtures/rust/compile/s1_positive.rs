pub fn probe() -> usize {
    let x = String::from("owned");
    let y = x;
    y.len()
}
