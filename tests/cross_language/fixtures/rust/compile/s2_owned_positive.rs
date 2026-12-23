pub fn probe() -> usize {
    let buf = String::from("borrowed");
    let owned = buf.as_str().to_owned();
    drop(buf);
    owned.len()
}
