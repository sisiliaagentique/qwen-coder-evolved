//! Fixed-capacity ring buffer: when it is full, the oldest item is overwritten.

pub struct RingBuffer<T> {
    data: Vec<Option<T>>,
    head: usize, // next item to read
    len: usize,
}

impl<T> RingBuffer<T> {
    pub fn new(capacity: usize) -> Self {
        assert!(capacity > 0, "zero capacity");
        RingBuffer { data: (0..capacity).map(|_| None).collect(), head: 0, len: 0 }
    }

    pub fn len(&self) -> usize {
        self.len
    }

    pub fn is_empty(&self) -> bool {
        self.len == 0
    }

    pub fn push(&mut self, value: T) {
        let cap = self.data.len();
        let tail = (self.head + self.len) % cap;
        self.data[tail] = Some(value);
        if self.len == cap {
            self.head = (self.head + 1) % cap;
        } else {
            self.len += 1;
        }
    }

    pub fn pop(&mut self) -> Option<T> {
        if self.len == 0 {
            return None;
        }
        let value = self.data[self.head].take();
        self.head += 1;
        self.len -= 1;
        value
    }
}
