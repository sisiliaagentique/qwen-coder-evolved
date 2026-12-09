#include <stdio.h>
#include "../words.h"

static int failures = 0;
#define CHECK(expr, expected) do { int got = (expr); if (got != (expected)) { \
    printf("FAIL %s: got %d, expected %d\n", #expr, got, (expected)); failures++; } } while (0)

int main(void) {
    CHECK(count_words("hello big world"), 3);
    CHECK(count_words(""), 0);
    CHECK(count_words("one"), 1);
    CHECK(count_words("  two   words  "), 2);
    CHECK(count_words("a\tb\nc"), 3);
    CHECK(count_words("   "), 0);
    if (failures) { printf("%d test(s) failed\n", failures); return 1; }
    printf("all tests pass\n");
    return 0;
}
