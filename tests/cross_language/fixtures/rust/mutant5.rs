#[derive(Debug, PartialEq, Eq)] pub struct Overflow;
#[derive(Debug, PartialEq, Eq)] pub struct Bad(pub usize);
#[derive(Debug, PartialEq, Eq)] pub enum Slot { Missing, Null, Value(i32) }
#[derive(Debug, PartialEq, Eq)] pub enum TextError { Invalid, Range, Boundary }

pub fn add(a: i32, b: i32) -> Result<i32, Overflow> { a.checked_add(b).ok_or(Overflow) }
pub fn remove(xs: &mut Vec<i32>, key: i32) -> usize {
    let before = xs.len();
    xs.retain(|item| *item != key);
    before - xs.len()
}
pub fn lookup(value: Option<Option<i32>>) -> Slot {
    match value { None => Slot::Missing, Some(None) => Slot::Null,
                  Some(Some(n)) => Slot::Value(n) }
}
pub fn accept(items: &[i32], log: &mut Vec<i32>) -> Result<(), Bad> {
    for (index, item) in items.iter().enumerate() {
        if *item < 0 { return Err(Bad(index)); }
        log.push(*item);
    }
    Ok(())
}
pub fn first<I: Iterator<Item=i32>>(it: &mut I) -> Option<i32> {
    let values: Vec<i32> = it.collect();
    values.into_iter().find(|item| *item > 0)
}
pub fn prefix(raw: &[u8], n: usize) -> Result<&[u8], TextError> {
    let text = std::str::from_utf8(raw).map_err(|_| TextError::Invalid)?;
    if n > raw.len() { return Err(TextError::Range); }
    if !text.is_char_boundary(n) { return Err(TextError::Boundary); }
    Ok(&raw[..n])
}
