"""Politique d'accès aux fichiers : confinement au workspace, fichiers sensibles, limites.

Toute résolution de chemin passe par `Workspace.resolve()` :
- chemins relatifs résolus depuis la racine du workspace, absolus acceptés seulement s'ils y sont ;
- `..` et liens symboliques résolus (realpath) AVANT le contrôle : un lien qui sort du workspace est refusé ;
- fichiers sensibles (secrets, clés, bases de mots de passe) refusés par défaut.
"""
from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass, field
from pathlib import Path


class AccessDenied(Exception):
    """Accès refusé par la politique (hors workspace, sensible, trop gros…)."""


# Noms de fichiers ou de dossiers jamais lus (comparaison insensible à la casse, motifs fnmatch).
SENSITIVE_PATTERNS: tuple[str, ...] = (
    ".env", ".env.*", "*.env", ".envrc", ".netrc", ".npmrc", ".pypirc", ".git-credentials",
    "*.pem", "*.key", "*.p12", "*.pfx", "*.keystore", "*.jks", "*.kdbx",
    "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "known_hosts", "authorized_keys",
    "credentials", "credentials.*", "secrets.*", "*secret*.json", "*.tfstate", "*.tfvars",
    "service-account*.json", ".htpasswd", "shadow", "passwd",
)
# Exception explicite : modèles de configuration sans secrets.
SENSITIVE_ALLOW: tuple[str, ...] = (".env.example", ".env.sample", ".env.template")
SENSITIVE_DIRS: tuple[str, ...] = (".ssh", ".gnupg", ".aws", ".kube", ".docker")
# Dossiers non parcourus par la recherche et le listage récursif (volumineux ou internes).
SKIP_DIRS: tuple[str, ...] = (".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache",
                              ".pytest_cache", ".ruff_cache", "dist", "build", ".next", "Packages")


@dataclass(frozen=True)
class Limits:
    max_read_bytes: int = 64_000        # taille max d'un fichier lisible
    max_read_lines: int = 80            # lignes renvoyées par lecture (contexte 4 096)
    max_line_chars: int = 400           # longueur max d'une ligne renvoyée
    max_list_entries: int = 200
    max_list_depth: int = 3
    max_search_results: int = 40
    max_search_files: int = 5_000
    max_search_file_bytes: int = 1_000_000
    max_tool_output_chars: int = 3_000  # sortie max d'un outil transmise au modèle (≈ 1 000 tokens)
    max_iterations: int = 8
    git_timeout_s: float = 10.0


@dataclass
class Workspace:
    root: Path
    limits: Limits = field(default_factory=Limits)
    allow_sensitive: bool = False

    def __post_init__(self) -> None:
        self.root = Path(os.path.realpath(self.root))
        if not self.root.is_dir():
            raise ValueError(f"workspace introuvable : {self.root}")

    def resolve(self, path: str | os.PathLike[str] = ".") -> Path:
        raw = Path(os.path.expanduser(str(path))) if str(path).startswith("~") else Path(str(path))
        candidate = raw if raw.is_absolute() else self.root / raw
        real = Path(os.path.realpath(candidate))
        if real != self.root and self.root not in real.parents:
            raise AccessDenied(f"hors du dossier de travail : {path}. Pour agir dans un autre dossier, l'utilisateur doit "
                               "l'ouvrir comme dossier de travail (autorisation explicite) ; ne crée pas de copie ici.")
        if not self.allow_sensitive:
            self.check_not_sensitive(real)
        return real

    def check_not_sensitive(self, real: Path) -> None:
        rel_parts = real.relative_to(self.root).parts if real != self.root else ()
        for part in rel_parts[:-1]:
            if part.lower() in SENSITIVE_DIRS:
                raise AccessDenied(f"dossier sensible : {part}")
        name = real.name.lower()
        if rel_parts and rel_parts[-1].lower() in SENSITIVE_DIRS:
            raise AccessDenied(f"dossier sensible : {real.name}")
        if name in SENSITIVE_ALLOW:
            return
        if any(fnmatch.fnmatch(name, pat) for pat in SENSITIVE_PATTERNS):
            raise AccessDenied(f"fichier sensible refusé par défaut : {real.name}")

    def is_sensitive(self, real: Path) -> bool:
        try:
            self.check_not_sensitive(real)
            return False
        except AccessDenied:
            return True

    def rel(self, real: Path) -> str:
        return "." if real == self.root else real.relative_to(self.root).as_posix()

    def describe(self) -> str:
        lim = self.limits
        return (
            f"Workspace : {self.root}\n"
            f"Mode : LECTURE SEULE (aucune écriture, aucune commande arbitraire)\n"
            f"Outils : list_directory, read_file, search_text, git_inspect (actions fixes : status, log, branches, diff_stat)\n"
            f"Fichiers sensibles : {'AUTORISÉS (--allow-sensitive)' if self.allow_sensitive else 'refusés (.env, clés, credentials…)'}\n"
            f"Limites : lecture {lim.max_read_bytes // 1000} Ko / {lim.max_read_lines} lignes, "
            f"{lim.max_search_results} résultats de recherche, sortie {lim.max_tool_output_chars} caractères, "
            f"{lim.max_iterations} itérations"
        )
