pub fn probe() -> usize {
    let x = String::from("owned");
    let _y = x;
    x.len()
}
