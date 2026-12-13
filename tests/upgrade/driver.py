"""Start in a fresh interpreter for each upgrade, importing only the installed host code."""
import json
from pathlib import Path
import sys

project = Path.cwd()
sys.path.insert(0, str(project))
from scripts import scheduled_backup, update

assert Path(update.__file__).resolve() == project / 'scripts/update.py'
release = None if sys.argv[1] == 'refresh' else json.loads(sys.argv[1])


class TestDocker(scheduled_backup.Docker):
    def call(self, *args, **kwargs):
        # Local CI images have no registry. Keep the actual pull for published digests.
        if release and args == ('pull', release['image']) and release['image'].startswith('raypage-ci-'):
            self.inspect(release['image'])
            return ''
        return super().call(*args, **kwargs)


docker = TestDocker()
if (project / 'raypage').exists():
    from scripts import raypage
    installation = raypage.Installation(project, docker, raypage.load_settings(project))
    if release is None:
        raypage.refresh_host_files(installation, print)
        sys.exit(0)
    reproduce = sys.argv[2:] == ['reproduce']
    try:
        result = raypage.run_update(installation, fetch=lambda _: release, assume_yes=True)
    except scheduled_backup.BackupError as exc:
        if reproduce and 'requires exactly one Docker network' in str(exc):
            sys.exit(0)
        raise
    assert not reproduce, 'Expected the original 0.2.13 tunnel check to block this upgrade'
else:
    # Releases before the host CLI shipped scripts/update.py with the image.
    compose = update.Compose(project, project / '.env', [project / name for name in sys.argv[2:]], docker)
    result = update.install(release, compose, project / '.work/update-backups')
assert result['phase'] == 'complete' and result['backup_verified']
