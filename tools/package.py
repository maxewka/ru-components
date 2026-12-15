"""Build the skill from the distribution allowlist and test the installed layout."""
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FILES = [
    'SKILL.md', 'agents/openai.yaml', 'CATALOG.md', 'IMPORT.md', 'README.md',
    'VERSION', 'requirements.txt', 'examples/KiCad-BOM.csv', 'examples/Учебная плата.komplekt',
    'scripts/root.pem', 'scripts/calculator.mjs',
]
MODULES = """approvals excel_finish excel_report intake lcsc_resolver lookup procurement
production project recognition standards test_intake test_lcsc test_lookup test_production
test_reserve test_speed test_split vendor_files""".split()
FILES.extend('scripts/' + name + '.py' for name in MODULES)


def main():
    version = (ROOT / 'VERSION').read_text('utf8').strip()
    if not re.fullmatch(r'(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}', version):
        raise SystemExit('Expected a stable version in VERSION')
    if os.getenv('GITHUB_REF_TYPE') == 'tag' and os.getenv('GITHUB_REF_NAME') != 'v' + version:
        raise SystemExit('Tag does not match VERSION')
    archive = ROOT / 'dist' / f'ru-components-{version}.zip'
    archive.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        for name in sorted(FILES):
            path = ROOT / name
            if path.resolve() != path or not path.is_file():
                raise SystemExit('Invalid distribution file: ' + name)
            info = zipfile.ZipInfo('ru-components/' + name)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, path.read_bytes())
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(archive) as z:
        z.extractall(tmp)
        folder = Path(tmp) / 'ru-components'
        env = os.environ.copy()
        env.pop('PYTHONPATH', None)
        for args in (['scripts/project.py', 'examples/KiCad-BOM.csv', '--audit', '--no-standards'],
                     ['scripts/project.py', 'examples/Учебная плата.komplekt', '--boards', '100']):
            subprocess.run([sys.executable, '-B', *args], cwd=folder, env=env, check=True, stdout=subprocess.DEVNULL)
    print(archive.name, hashlib.sha256(archive.read_bytes()).hexdigest())


if __name__ == '__main__':
    main()
