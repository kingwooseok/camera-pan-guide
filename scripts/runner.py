"""Windows Runner에서 Docker 경로와 작업 요약을 준비한다."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

if sys.argv[1] == 'login':
    docker = shutil.which('docker')
    if not docker:
        docker = str(Path(os.environ['LOCALAPPDATA']) / 'Programs/DockerDesktop/resources/bin/docker.exe')
    with Path(os.environ['GITHUB_PATH']).open('a', encoding='utf-8') as stream:
        stream.write(str(Path(docker).parent) + '\n')
    subprocess.run([docker,'login','ghcr.io','-u','kingwooseok','--password-stdin'],
                   input=os.environ['REGISTRY_TOKEN'], text=True, check=True, timeout=60)
elif sys.argv[1] == 'summary':
    source = Path('artifacts/deploy-summary.md')
    if source.exists():
        with Path(os.environ['GITHUB_STEP_SUMMARY']).open('a', encoding='utf-8') as stream:
            stream.write(source.read_text(encoding='utf-8'))
