pub fn probe() -> usize {
    let buf = String::from("borrowed");
    let view = buf.as_str();
    drop(buf);
    view.len()
}
