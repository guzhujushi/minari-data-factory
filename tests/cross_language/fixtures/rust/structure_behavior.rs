//! Independent handwritten Rust event oracle for S3-S6. No external crates.
#[test]
fn s3_lazy() {
    fn run(take: bool, eager: bool) -> Vec<&'static str> {
        let mut events = vec!["predicate"];
        if eager || take { events.push("write"); }
        events.push("merge");
        events
    }
    assert_eq!(run(true, false), ["predicate", "write", "merge"]);
    assert_eq!(run(false, false), ["predicate", "merge"]);
    assert_ne!(run(false, true), ["predicate", "merge"]);
}
#[test]
fn s4_failure() {
    fn run(open: bool, write: bool, unguarded: bool) -> (Vec<&'static str>, &'static str) {
        let mut events = vec!["open"];
        if !open { events.push("finish"); return (events, "OpenError"); }
        events.push("write");
        if write || unguarded { events.push("publish"); }
        if !write { events.push("diagnose"); }
        events.push("finish");
        (events, if write { "Value" } else { "WriteError" })
    }
    assert_eq!(run(false, false, false), (vec!["open", "finish"], "OpenError"));
    assert_eq!(run(true, false, false), (vec!["open", "write", "diagnose", "finish"], "WriteError"));
    assert_eq!(run(true, true, false), (vec!["open", "write", "publish", "finish"], "Value"));
    assert_ne!(run(true, false, true).0, run(true, false, false).0);
}
#[test]
fn s5_resource() {
    fn run(path: &str, fault: &str) -> Vec<&'static str> {
        let mut events = vec!["open"];
        if path == "open_fail" { return events; }
        events.push("use");
        if fault == "early_release" { events.push("finish"); }
        if path == "transfer" { events.push("transfer"); }
        if fault != "missing_release" { events.push("finish"); }
        if fault == "double_release" { events.push("finish"); }
        if fault == "use_after_release" { events.push("use"); }
        events
    }
    for path in ["normal", "use_fail", "early_exit"] {
        assert_eq!(run(path, ""), ["open", "use", "finish"]);
    }
    assert_eq!(run("open_fail", ""), ["open"]);
    assert_eq!(run("transfer", ""), ["open", "use", "transfer", "finish"]);
    for fault in ["early_release", "missing_release", "double_release", "use_after_release"] {
        assert_ne!(run("normal", fault), run("normal", ""));
    }
}
#[test]
fn s6_states() {
    fn run(state: &str) -> (Vec<String>, String) {
        let outcome = match state {
            "checked" => "Overflow".to_string(),
            "wrapping" => format!("Value:{}", i32::MAX.wrapping_add(1)),
            "saturating" => format!("Value:{}", i32::MAX.saturating_add(1)),
            _ => panic!("unreviewed state"),
        };
        (vec![format!("add:{state}"), "classify".into()], outcome)
    }
    assert_eq!(run("checked").1, "Overflow");
    assert_eq!(run("wrapping").1, "Value:-2147483648");
    assert_eq!(run("saturating").1, "Value:2147483647");
    assert_eq!(run("checked").0, ["add:checked", "classify"]);
    assert_ne!(run("checked"), run("wrapping"));
}
