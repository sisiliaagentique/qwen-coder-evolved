use ringbuffer::RingBuffer;

#[test]
fn fifo_order() {
    let mut r = RingBuffer::new(3);
    r.push(1);
    r.push(2);
    assert_eq!(r.pop(), Some(1));
    assert_eq!(r.pop(), Some(2));
    assert_eq!(r.pop(), None);
}

#[test]
fn overwrite_oldest_when_full() {
    let mut r = RingBuffer::new(2);
    r.push(1);
    r.push(2);
    r.push(3);
    assert_eq!(r.pop(), Some(2));
    assert_eq!(r.pop(), Some(3));
}

#[test]
fn wraps_around_many_times() {
    let mut r = RingBuffer::new(3);
    for i in 0..10 {
        r.push(i);
        assert_eq!(r.pop(), Some(i));
    }
    assert!(r.is_empty());
}
