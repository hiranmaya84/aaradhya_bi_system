"""Build signed release Android APK (dist/AaradhyaFieldCompanion-v2.5.0.apk)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.config import APK_FILENAME
ANDROID_DIR = ROOT_DIR / "mobile_android"
TOOLS_DIR = Path(r"C:\Users\Admin\rea-work\tools")


def _find_jdk() -> Path:
    for cand in (TOOLS_DIR / "jdk-21.0.13+9", Path(os.environ.get("JAVA_HOME", ""))):
        if (cand / "bin" / "javac.exe").exists() or (cand / "bin" / "javac").exists():
            return cand
    raise FileNotFoundError("JDK 17/21 not found. Expected jdk-21.0.13+9.")


def _find_sdk() -> Path:
    for cand in (
        TOOLS_DIR / "android-sdk",
        Path(os.environ.get("ANDROID_HOME", "")),
        Path(os.environ.get("ANDROID_SDK_ROOT", "")),
    ):
        if (cand / "platforms" / "android-35").exists():
            return cand
    raise FileNotFoundError("Android SDK (android-35) not found.")


def _find_gradle() -> str:
    bat = TOOLS_DIR / "gradle-8.10.2" / "bin" / "gradle.bat"
    if bat.exists():
        return str(bat)
    found = shutil.which("gradle")
    if found:
        return found
    raise FileNotFoundError("Gradle 8.10.2 not found.")


def build_apk() -> Path:
    jdk = _find_jdk()
    sdk = _find_sdk()
    gradle_cmd = _find_gradle()

    ks_dir = ROOT_DIR / "dist" / "keystore"
    ks_dir.mkdir(parents=True, exist_ok=True)
    ks_path = Path(os.environ.get("AARADHYA_KEYSTORE_PATH", ks_dir / "aaradhya_field.jks"))
    require_env = os.environ.get("AARADHYA_REQUIRE_ENV_SIGNING", "").strip() == "1"
    if require_env and (not os.environ.get("AARADHYA_KEYSTORE_PASS") or not os.environ.get("AARADHYA_KEY_PASS")):
        raise RuntimeError(
            "AARADHYA_REQUIRE_ENV_SIGNING=1 is set; export AARADHYA_KEYSTORE_PASS and AARADHYA_KEY_PASS explicitly."
        )
    if not os.environ.get("AARADHYA_KEYSTORE_PASS"):
        print("[WARNING] Using local development fallback keystore credentials; set AARADHYA_KEYSTORE_PASS/AARADHYA_KEY_PASS for production signing.")
    ks_pass = os.environ.get("AARADHYA_KEYSTORE_PASS", "aaradhya210")
    ks_alias = os.environ.get("AARADHYA_KEY_ALIAS", "aaradhya_field")
    ks_key_pass = os.environ.get("AARADHYA_KEY_PASS", "aaradhya210")

    keytool = jdk / "bin" / ("keytool.exe" if os.name == "nt" else "keytool")
    if not ks_path.exists():
        subprocess.run(
            [
                str(keytool),
                "-genkeypair",
                "-v",
                "-keystore",
                str(ks_path),
                "-storepass",
                ks_pass,
                "-alias",
                ks_alias,
                "-keypass",
                ks_key_pass,
                "-keyalg",
                "RSA",
                "-keysize",
                "2048",
                "-validity",
                "10000",
                "-dname",
                "CN=Aaradhya Pharmaceuticals, OU=FieldBI, O=Aaradhya, L=Padampur, S=Odisha, C=IN",
            ],
            check=True,
        )

    local_props = ANDROID_DIR / "local.properties"
    sdk_line = str(sdk).replace("\\", "\\\\")
    local_props.write_text(f"sdk.dir={sdk_line}\n", encoding="utf-8")

    env = os.environ.copy()
    env["JAVA_HOME"] = str(jdk)
    env["ANDROID_HOME"] = str(sdk)
    env["ANDROID_SDK_ROOT"] = str(sdk)
    env["AARADHYA_KEYSTORE_PATH"] = str(ks_path)
    env["AARADHYA_KEYSTORE_PASS"] = ks_pass
    env["AARADHYA_KEY_ALIAS"] = ks_alias
    env["AARADHYA_KEY_PASS"] = ks_key_pass
    env["PATH"] = f"{jdk / 'bin'}{os.pathsep}{env.get('PATH', '')}"

    subprocess.run(
        [
            gradle_cmd,
            "--no-daemon",
            "-Dorg.gradle.internal.http.connectionTimeout=60000",
            "-Dorg.gradle.internal.http.socketTimeout=120000",
            ":app:assembleRelease",
        ],
        cwd=str(ANDROID_DIR),
        env=env,
        check=True,
    )

    apk_src = ANDROID_DIR / "app" / "build" / "outputs" / "apk" / "release" / "app-release.apk"
    if not apk_src.exists():
        raise FileNotFoundError(f"Expected release APK missing at {apk_src}")

    dest = ROOT_DIR / "dist" / APK_FILENAME
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(apk_src, dest)
    return dest


if __name__ == "__main__":
    out = build_apk()
    print(f"Built signed release APK: {out} ({out.stat().st_size} bytes)")
