"""Safe system cleaner scanner & user-confirmed deletion engine.

Guarantees:
1. NEVER deletes files without explicit confirmation and path validation.
2. Only permits deletions strictly within discovered safe cleanup roots.
3. Skips locked/in-use/protected files gracefully without crashing.
"""

from __future__ import annotations

import os
import stat
import tempfile
import time
from pathlib import Path
from typing import Any

DOWNLOADS_LARGE_THRESHOLD_BYTES = 50 * 1024 * 1024  # 50 MB
DOWNLOADS_OLD_THRESHOLD_DAYS = 30
MAX_PREVIEW_ITEMS_PER_CATEGORY = 150


def format_bytes(size: int | float) -> str:
    val = float(max(size, 0))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{val:.1f} TB"


def _get_scan_targets() -> list[dict[str, Any]]:
    """Dynamically resolve safe cleanup target directories for the current user/OS."""
    targets: list[dict[str, Any]] = []
    home = Path.home()
    local_app = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
    roaming_app = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))

    # 1. User TEMP
    user_temp = Path(os.environ.get("TEMP") or os.environ.get("TMP") or tempfile.gettempdir())
    targets.append(
        {
            "id": "user_temp",
            "label": "Kullanıcı Geçici Dosyaları (%TEMP%)",
            "description": "Uygulamaların bıraktığı geçici dosyalar.",
            "paths": [user_temp],
            "default_selected": True,
            "mode": "all",
        }
    )

    # 2. Windows Temp
    if os.name == "nt":
        win_dir = Path(os.environ.get("SystemRoot", r"C:\Windows"))
        win_temp = win_dir / "Temp"
        targets.append(
            {
                "id": "windows_temp",
                "label": "Windows Temp (C:\\Windows\\Temp)",
                "description": "Sistem düzeyindeki geçici dosyalar (kilitli olanlar atlanır).",
                "paths": [win_temp],
                "default_selected": True,
                "mode": "all",
            }
        )

    # 3. Browser caches (Chrome, Edge, Brave, Opera, Firefox)
    browser_cache_paths: list[Path] = [
        local_app / "Google" / "Chrome" / "User Data" / "Default" / "Cache",
        local_app / "Google" / "Chrome" / "User Data" / "Default" / "Code Cache",
        local_app / "Microsoft" / "Edge" / "User Data" / "Default" / "Cache",
        local_app / "Microsoft" / "Edge" / "User Data" / "Default" / "Code Cache",
        local_app / "BraveSoftware" / "Brave-Browser" / "User Data" / "Default" / "Cache",
        roaming_app / "Opera Software" / "Opera Stable" / "Cache",
    ]
    ff_profiles = local_app / "Mozilla" / "Firefox" / "Profiles"
    if ff_profiles.exists():
        try:
            for prof in ff_profiles.iterdir():
                if prof.is_dir():
                    browser_cache_paths.append(prof / "cache2")
        except OSError:
            pass

    targets.append(
        {
            "id": "browser_cache",
            "label": "Tarayıcı Önbellekleri",
            "description": "Chrome, Edge, Brave, Opera ve Firefox önbellek dosyaları (giriş bilgileri silinmez).",
            "paths": browser_cache_paths,
            "default_selected": True,
            "mode": "all",
        }
    )

    # 4. Downloads large/old files (NOT pre-selected for safety!)
    downloads = home / "Downloads"
    targets.append(
        {
            "id": "downloads_review",
            "label": "İndirilenler (Büyük / Eski Dosyalar)",
            "description": f"{DOWNLOADS_LARGE_THRESHOLD_BYTES // (1024*1024)} MB üstü veya {DOWNLOADS_OLD_THRESHOLD_DAYS} günden eski dosyalar. Varsayılan olarak seçili değildir.",
            "paths": [downloads],
            "default_selected": False,
            "mode": "large_or_old",
        }
    )

    return targets


def _allowed_root_paths() -> list[Path]:
    roots: list[Path] = []
    for target in _get_scan_targets():
        for p in target["paths"]:
            try:
                roots.append(p.resolve())
            except OSError:
                continue
    return roots


def _is_path_allowed(candidate: Path, allowed_roots: list[Path]) -> bool:
    try:
        resolved = candidate.resolve()
    except OSError:
        return False
    for root in allowed_roots:
        try:
            if resolved == root:
                return False  # Never delete the root folder itself
            resolved.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def scan_cleanup_targets() -> dict[str, Any]:
    """Scan safe cleanup categories without deleting anything."""
    now = time.time()
    categories: list[dict[str, Any]] = []
    grand_total_bytes = 0
    grand_total_files = 0

    for target in _get_scan_targets():
        cat_files: list[dict[str, Any]] = []
        cat_bytes = 0
        cat_count = 0
        cat_skipped_scan = 0
        mode = target.get("mode", "all")

        for root in target["paths"]:
            if not root.exists():
                continue
            try:
                for dirpath, _dirnames, filenames in os.walk(root):
                    for fname in filenames:
                        fpath = Path(dirpath) / fname
                        try:
                            st = fpath.stat()
                        except (PermissionError, FileNotFoundError, OSError):
                            cat_skipped_scan += 1
                            continue

                        age_days = round((now - st.st_mtime) / 86400.0, 1)
                        if mode == "large_or_old":
                            is_large = st.st_size >= DOWNLOADS_LARGE_THRESHOLD_BYTES
                            is_old = age_days >= DOWNLOADS_OLD_THRESHOLD_DAYS
                            if not (is_large or is_old):
                                continue

                        cat_count += 1
                        cat_bytes += st.st_size
                        if len(cat_files) < MAX_PREVIEW_ITEMS_PER_CATEGORY:
                            cat_files.append(
                                {
                                    "name": fname,
                                    "path": str(fpath),
                                    "size_bytes": st.st_size,
                                    "size_human": format_bytes(st.st_size),
                                    "age_days": age_days,
                                    "category": target["id"],
                                }
                            )
            except (PermissionError, OSError):
                cat_skipped_scan += 1
                continue

        # Sort preview by largest first so user sees biggest space savers
        cat_files.sort(key=lambda x: x["size_bytes"], reverse=True)

        categories.append(
            {
                "id": target["id"],
                "label": target["label"],
                "description": target["description"],
                "default_selected": target["default_selected"],
                "file_count": cat_count,
                "total_bytes": cat_bytes,
                "total_human": format_bytes(cat_bytes),
                "skipped_during_scan": cat_skipped_scan,
                "truncated": cat_count > len(cat_files),
                "files": cat_files,
            }
        )
        grand_total_bytes += cat_bytes
        grand_total_files += cat_count

    return {
        "scanned_at": now,
        "total_files": grand_total_files,
        "total_bytes": grand_total_bytes,
        "total_human": format_bytes(grand_total_bytes),
        "categories": categories,
    }


def clean_selected_files(
    paths: list[str] | None = None,
    category_ids: list[str] | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Safely delete explicitly confirmed files, skipping locked/in-use items.

    Requires confirm=True to proceed.
    """
    if not confirm:
        return {
            "ok": False,
            "message": "Güvenlik nedeniyle kullanıcı onayı (confirm=true) olmadan hiçbir dosya silinmez.",
            "files_deleted": 0,
            "bytes_freed": 0,
            "bytes_freed_human": "0 B",
            "skipped_count": 0,
            "skipped_sample": [],
        }

    allowed_roots = _allowed_root_paths()
    targets_to_delete: list[tuple[Path, str]] = []
    seen: set[str] = set()

    # 1. Explicit file paths provided by user
    if paths:
        for p_str in paths:
            p = Path(p_str)
            key = os.path.normcase(str(p))
            if key in seen:
                continue
            if _is_path_allowed(p, allowed_roots):
                seen.add(key)
                targets_to_delete.append((p, "selected"))

    # 2. Optional full-category cleanup (for categories whose preview was truncated)
    if category_ids:
        now = time.time()
        allowed_cat_ids = set(category_ids)
        for target in _get_scan_targets():
            if target["id"] not in allowed_cat_ids:
                continue
            mode = target.get("mode", "all")
            for root in target["paths"]:
                if not root.exists():
                    continue
                try:
                    for dirpath, _dirnames, filenames in os.walk(root):
                        for fname in filenames:
                            fpath = Path(dirpath) / fname
                            key = os.path.normcase(str(fpath))
                            if key in seen:
                                continue
                            if mode == "large_or_old":
                                try:
                                    st = fpath.stat()
                                    age_days = (now - st.st_mtime) / 86400.0
                                    if not (
                                        st.st_size >= DOWNLOADS_LARGE_THRESHOLD_BYTES
                                        or age_days >= DOWNLOADS_OLD_THRESHOLD_DAYS
                                    ):
                                        continue
                                except OSError:
                                    continue
                            seen.add(key)
                            targets_to_delete.append((fpath, target["id"]))
                except (PermissionError, OSError):
                    continue

    deleted_count = 0
    bytes_freed = 0
    skipped_count = 0
    skipped_sample: list[str] = []
    per_category: dict[str, int] = {}

    for fpath, cat_id in targets_to_delete:
        try:
            if not fpath.exists() or not fpath.is_file():
                continue
            if not _is_path_allowed(fpath, allowed_roots):
                skipped_count += 1
                continue
            size = fpath.stat().st_size
            try:
                fpath.unlink()
            except PermissionError:
                # Some Windows temp/cache files are marked read-only
                os.chmod(fpath, stat.S_IWRITE)
                fpath.unlink()
            deleted_count += 1
            bytes_freed += size
            per_category[cat_id] = per_category.get(cat_id, 0) + 1
        except (PermissionError, OSError):
            skipped_count += 1
            if len(skipped_sample) < 15:
                skipped_sample.append(fpath.name)
            continue

    return {
        "ok": True,
        "files_deleted": deleted_count,
        "bytes_freed": bytes_freed,
        "bytes_freed_human": format_bytes(bytes_freed),
        "skipped_count": skipped_count,
        "skipped_sample": skipped_sample,
        "categories": per_category,
        "message": (
            f"{deleted_count} dosya silindi ({format_bytes(bytes_freed)} boşaltıldı). "
            f"{skipped_count} kilitli/erişilemeyen dosya güvenle atlandı."
        ),
    }
