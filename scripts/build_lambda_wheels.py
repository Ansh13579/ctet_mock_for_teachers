"""Build the SAM Lambda package with Amazon Linux-compatible binary wheels."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import mkdtemp


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build-root', type=Path, default=ROOT / 'build')
    build_root = parser.parse_args().build_root.resolve()
    uv = shutil.which('uv')
    if not uv:
        raise SystemExit('uv is required for the wheel build. The container build uses Docker instead.')
    source = build_root / 'aws'
    if not (source / '.ctet-aws-build').is_file():
        raise SystemExit('Run scripts/prepare_aws.py before building Lambda wheels.')
    output = build_root / 'sam'
    output.mkdir(parents=True, exist_ok=True)
    package = Path(mkdtemp(prefix='lambda-', dir=output))
    for name in ('app', 'resources', 'web'):
        shutil.copytree(source / name, package / name, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    build_env = {**os.environ, 'UV_CACHE_DIR': str(build_root / 'uv-cache')}
    subprocess.run([
        uv, '--no-config', 'pip', 'install', '--python', sys.executable,
        '--python-platform', 'x86_64-manylinux_2_28', '--python-version', '3.12',
        '--only-binary', ':all:', '--target', str(package),
        '--requirement', str(source / 'requirements.txt'),
    ], env=build_env, check=True)
    files = [path for path in package.rglob('*') if path.is_file()]
    if any(path.suffix.lower() in {'.pyd', '.dll'} for path in files):
        raise SystemExit('The Lambda package unexpectedly contains Windows binaries.')
    if sum(path.stat().st_size for path in files) > 250 * 1024 * 1024:
        raise SystemExit('The Lambda package exceeds the 250 MB uncompressed size limit.')
    template = (ROOT / 'infra/template.yaml').read_text(encoding='utf-8')
    original = 'CodeUri: ../build/aws/'
    if template.count(original) != 1:
        raise SystemExit('The SAM template must have one shared Lambda source location.')
    (output / 'template.yaml').write_text(template.replace(original, f'CodeUri: {package.name}/'), encoding='utf-8')
    print(f'Built Lambda package from {len(files)} files at {package}')


if __name__ == '__main__':
    main()
