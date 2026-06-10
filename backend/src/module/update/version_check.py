import semver

from module.conf import BASE_VERSION, VERSION, VERSION_PATH


def _migration_version() -> str | None:
    """返回用于版本迁移判断的 SemVer 版本号。

    VERSION 仅用于显示, 定制版可能是非 SemVer 字符串(如 "custom");
    此时回落到上游基线 BASE_VERSION, 以保留跨版本迁移触发语义。
    若都不是合法 SemVer(开发环境), 返回 None 表示跳过迁移检查。
    """
    for candidate in (VERSION, BASE_VERSION):
        if candidate and semver.VersionInfo.is_valid(candidate):
            return candidate
    return None


def version_check() -> tuple[bool, int | None]:
    """Check if version has changed.

    Returns:
        A tuple of (is_same_version, last_minor_version).
        last_minor_version is None if no upgrade is needed.
    """
    if VERSION == "DEV_VERSION":
        return True, None
    if VERSION == "local":
        return True, None
    now_version = _migration_version()
    if now_version is None:
        return True, None
    if not VERSION_PATH.exists():
        with open(VERSION_PATH, "w") as f:
            f.write(now_version + "\n")
        return False, None
    else:
        with open(VERSION_PATH, "r+") as f:
            # Read last version
            versions = f.readlines()
            last_version = versions[-1].strip()
            last_ver = semver.VersionInfo.parse(last_version)
            now_ver = semver.VersionInfo.parse(now_version)
            if now_ver.minor == last_ver.minor:
                return True, None
            else:
                if now_ver.minor > last_ver.minor:
                    f.write(now_version + "\n")
                    return False, last_ver.minor
                else:
                    return True, None
