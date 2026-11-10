CC ?= cc
CFLAGS ?= -Wall -Wextra -std=c11

test: build/test_words
	./build/test_words

build/test_words: words.c words.h tests/test_words.c
	mkdir -p build
	$(CC) $(CFLAGS) -o $@ words.c tests/test_words.c

clean:
	rm -rf build

.PHONY: test clean
