#include <stdio.h>
#include "../words.h"

static int failures = 0;
#define CHECK(expr, expected) do { int got = (expr); if (got != (expected)) { \
    printf("ÉCHEC %s : obtenu %d, attendu %d\n", #expr, got, (expected)); failures++; } } while (0)

int main(void) {
    CHECK(count_words("bonjour le monde"), 3);
    CHECK(count_words(""), 0);
    CHECK(count_words("un"), 1);
    CHECK(count_words("  deux   mots  "), 2);
    CHECK(count_words("a\tb\nc"), 3);
    CHECK(count_words("   "), 0);
    if (failures) { printf("%d test(s) en échec\n", failures); return 1; }
    printf("tous les tests passent\n");
    return 0;
}
