#include "words.h"
#include <ctype.h>

/* Counts the words in a string: runs of non-whitespace characters separated by whitespace. */
int count_words(const char *s) {
    int count = 0;
    if (s == 0 || *s == '\0') return 0;
    for (const char *p = s; *p; p++) {
        if (isspace((unsigned char)*p)) count++;
    }
    return count + 1;
}
