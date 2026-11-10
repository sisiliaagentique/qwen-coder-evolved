#include "words.h"
#include <ctype.h>

/* Compte les mots d'une chaîne : suites de caractères non blancs séparées par des blancs. */
int count_words(const char *s) {
    int count = 0;
    if (s == 0 || *s == '\0') return 0;
    for (const char *p = s; *p; p++) {
        if (isspace((unsigned char)*p)) count++;
    }
    return count + 1;
}
