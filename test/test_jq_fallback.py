"""Offline fallback checks. Never invoke the interactive installer or network."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HELPER = Path(__file__).resolve().parents[1] / "scripts" / "jq-fallback.sh"


class JqFallbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="jq-fallback-test-")
        self.root = Path(self.tmp.name)
        self.prefix = self.root / "install with spaces"
        (self.prefix / "bin").mkdir(parents=True)
        self.marker = self.root / "executed"
        self.payload = self.root / "payload"
        self.payload.write_text('#!/usr/bin/env bash\necho called >> "$MARKER"\necho "${VERSION:-jq-1.8.2}"\nexit "${VERSION_EXIT:-0}"\n')
        self.digest = hashlib.sha256(self.payload.read_bytes()).hexdigest()
        self.env = dict(os.environ, PREFIX=str(self.prefix), PAYLOAD=str(self.payload),
                        MARKER=str(self.marker), HELPER=str(HELPER), DIGEST=self.digest,
                        URL_LOG=str(self.root / "url"))
        self.addCleanup(self.tmp.cleanup)

    def run_shell(self, body, mocks=True):
        setup = 'set -u\nsource "$HELPER"\n'
        if mocks:
            setup += '''
# Synthetic checksum substituted ONLY in tests; production manifest is unchanged.
jq_checksum() { echo "$DIGEST"; }
curl() {
  printf '%s' "$4" > "$URL_LOG"
  cp "$PAYLOAD" "$3"
  return "${CURL_EXIT:-0}"
}
'''
        return subprocess.run(["bash", "-c", setup + body], env=self.env,
                              capture_output=True, text=True)

    def assert_clean(self):
        self.assertEqual(list((self.prefix / 'bin').glob('.jq-download.*')), [])

    def test_platform_mapping_and_manifest(self):
        pairs = [('Darwin x86_64', 'jq-macos-amd64'), ('Darwin arm64', 'jq-macos-arm64'),
                 ('Linux x86_64', 'jq-linux-amd64'), ('Linux aarch64', 'jq-linux-arm64'),
                 ('Linux armv7l', 'jq-linux-armhf')]
        for platform, asset in pairs:
            with self.subTest(platform=platform):
                p = self.run_shell(f'jq_asset "{platform}"; jq_checksum "{asset}"', False)
                self.assertEqual(p.returncode, 0, p.stderr)
                lines = p.stdout.splitlines()
                self.assertEqual(lines[0], asset)
                self.assertRegex(lines[1], r'^[a-f0-9]{64}$')

    def test_unsupported_architecture_never_downloads(self):
        for platform in ['Linux riscv64', 'Linux ppc64le', 'Linux armv8l', 'OpenBSD amd64']:
            p = self.run_shell(f'jq_download "$PREFIX" "{platform}"')
            self.assertNotEqual(p.returncode, 0)
            self.assertFalse(Path(self.env['URL_LOG']).exists())

    def test_success_installs_only_verified_version(self):
        p = self.run_shell('jq_download "$PREFIX" "Linux x86_64"')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual((self.prefix/'bin/jq').read_bytes(), self.payload.read_bytes())
        self.assertTrue(os.access(self.prefix/'bin/jq', os.X_OK))
        self.assertEqual(self.marker.read_text(), 'called\n')
        self.assertEqual(Path(self.env['URL_LOG']).read_text(),
                         'https://github.com/jqlang/jq/releases/download/jq-1.8.2/jq-linux-amd64')
        self.assert_clean()

    def test_bad_checksum_never_executes_and_preserves_existing(self):
        (self.prefix/'bin/jq').write_text('original')
        self.env['DIGEST'] = '0' * 64
        p = self.run_shell('jq_download "$PREFIX" "Linux x86_64"')
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(self.marker.exists())
        self.assertEqual((self.prefix/'bin/jq').read_text(), 'original')
        self.assert_clean()

    def test_partial_download_failure_preserves_existing(self):
        (self.prefix/'bin/jq').write_text('original')
        self.env['CURL_EXIT'] = '22'
        p = self.run_shell('jq_download "$PREFIX" "Linux x86_64"')
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(self.marker.exists())
        self.assertEqual((self.prefix/'bin/jq').read_text(), 'original')
        self.assert_clean()

    def test_wrong_version_preserves_existing(self):
        (self.prefix/'bin/jq').write_text('original')
        self.env['VERSION'] = 'jq-1.8.2-imposter'
        p = self.run_shell('jq_download "$PREFIX" "Linux x86_64"')
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual((self.prefix/'bin/jq').read_text(), 'original')
        self.assert_clean()

    def test_version_command_failure_preserves_existing(self):
        self.env['VERSION_EXIT'] = '1'
        p = self.run_shell('jq_download "$PREFIX" "Linux x86_64"')
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse((self.prefix/'bin/jq').exists())
        self.assert_clean()

    def test_corrupt_cache_decline_is_failure_without_execution(self):
        target = self.prefix/'bin/jq'
        target.write_bytes(self.payload.read_bytes())
        target.chmod(0o700)
        self.env['DIGEST'] = '0' * 64
        p = self.run_shell('export PATH="$PREFIX/bin:$PATH"; ask() { return 0; }; jq_ensure "$PREFIX" "Linux x86_64"')
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(self.marker.exists())
        self.assertFalse(Path(self.env['URL_LOG']).exists())

    def test_verified_cache_is_not_executed_or_downloaded(self):
        target = self.prefix/'bin/jq'
        target.write_bytes(self.payload.read_bytes())
        target.chmod(0o700)
        p = self.run_shell('export PATH="$PREFIX/bin:$PATH"; ask() { return 99; }; jq_ensure "$PREFIX" "Linux x86_64"')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(self.marker.exists())
        self.assertFalse(Path(self.env['URL_LOG']).exists())

    def test_symlink_cache_is_rejected(self):
        (self.prefix/'bin/jq').symlink_to(self.payload)
        p = self.run_shell('jq_verify "$PREFIX/bin/jq" jq-linux-amd64')
        self.assertNotEqual(p.returncode, 0)

    def test_download_rejects_symlink_destination_without_modifying_target(self):
        target = self.root / 'unrelated'
        target.write_text('preserve')
        (self.prefix/'bin/jq').symlink_to(target)
        p = self.run_shell('jq_download "$PREFIX" "Linux x86_64"')
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(target.read_text(), 'preserve')
        self.assertTrue((self.prefix/'bin/jq').is_symlink())
        self.assertFalse(Path(self.env['URL_LOG']).exists())

    def test_download_rejects_directory_destination(self):
        (self.prefix/'bin/jq').mkdir()
        p = self.run_shell('jq_download "$PREFIX" "Linux x86_64"')
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(list((self.prefix/'bin/jq').iterdir()), [])
        self.assertFalse(Path(self.env['URL_LOG']).exists())

    def test_shasum_fallback(self):
        p = self.run_shell('command() { if [ "$*" = "-v sha256sum" ]; then return 1; fi; builtin command "$@"; }; jq_verify "$PAYLOAD" jq-linux-amd64')
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_missing_hash_tools_fails_closed(self):
        p = self.run_shell('command() { return 1; }; jq_verify "$PAYLOAD" jq-linux-amd64')
        self.assertNotEqual(p.returncode, 0)


if __name__ == '__main__':
    unittest.main()
