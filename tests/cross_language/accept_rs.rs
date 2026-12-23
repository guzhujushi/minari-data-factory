mod candidate { include!(env!("CANDIDATE_RS")); }
use candidate::*;

#[test] fn group_1_add() {
    assert_eq!(add(0, 0), Ok(0));
    assert_eq!(add(i32::MAX, 0), Ok(i32::MAX));
    assert_eq!(add(i32::MAX, 1), Err(Overflow));
    assert_eq!(add(i32::MIN, -1), Err(Overflow));
}
#[test] fn group_2_remove() {
    for (before, key, count, after) in [
        (vec![3,2,3,1,2],3,2,vec![2,1,2]),
        (vec![],3,0,vec![]), (vec![3,3],3,2,vec![]),
        (vec![2,1],3,0,vec![2,1])] {
        let mut xs = before;
        assert_eq!(remove(&mut xs, key), count);
        assert_eq!(xs, after);
    }
}
#[test] fn group_3_lookup() {
    assert_eq!(lookup(None), Slot::Missing);
    assert_eq!(lookup(Some(None)), Slot::Null);
    assert_eq!(lookup(Some(Some(0))), Slot::Value(0));
    assert_eq!(lookup(Some(Some(7))), Slot::Value(7));
}
#[test] fn group_4_accept() {
    let mut log = vec![9];
    assert_eq!(accept(&[2,-1,4], &mut log), Err(Bad(1)));
    assert_eq!(log, vec![9,2]);
    let mut log = vec![9];
    assert_eq!(accept(&[-1], &mut log), Err(Bad(0)));
    assert_eq!(log, vec![9]);
    assert_eq!(accept(&[2,4], &mut log), Ok(()));
    assert_eq!(log, vec![9,2,4]);
}
struct Count<I> { inner: I, pulls: usize }
impl<I: Iterator<Item=i32>> Iterator for Count<I> {
    type Item = i32;
    fn next(&mut self) -> Option<i32> { self.pulls += 1; self.inner.next() }
}
#[test] fn group_5_first() {
    let mut it = Count { inner: vec![-1,2,3].into_iter(), pulls: 0 };
    assert_eq!(first(&mut it), Some(2));
    assert_eq!(it.pulls, 2);
    assert_eq!(it.collect::<Vec<_>>(), vec![3]);
    let mut empty = Count { inner: Vec::<i32>::new().into_iter(), pulls: 0 };
    assert_eq!(first(&mut empty), None);
    assert_eq!(empty.pulls, 1);
    let mut miss = Count { inner: vec![-1,0].into_iter(), pulls: 0 };
    assert_eq!(first(&mut miss), None);
    assert_eq!(miss.pulls, 3);
}
#[test] fn group_6_prefix() {
    assert_eq!(prefix(b"", 0), Ok(&b""[..]));
    assert_eq!(prefix("é".as_bytes(), 0), Ok(&b""[..]));
    assert_eq!(prefix("é".as_bytes(), 2), Ok("é".as_bytes()));
    assert_eq!(prefix("é".as_bytes(), 1), Err(TextError::Boundary));
    assert_eq!(prefix("é".as_bytes(), 3), Err(TextError::Range));
    assert_eq!(prefix(&[0xff], 0), Err(TextError::Invalid));
    assert_eq!(prefix(&[b'a',0xff], 1), Err(TextError::Invalid));
}
