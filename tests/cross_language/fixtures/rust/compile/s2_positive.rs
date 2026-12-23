pub fn probe() -> usize {
    let buf = String::from("borrowed");
    let view = buf.as_str();
    let result = view.len();
    drop(buf);
    result
}
