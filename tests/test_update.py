import copy
import json
from pathlib import Path

import pytest

from scripts import update
from scripts import scheduled_backup
from scripts.release_info import SOURCE
from test_scheduled_backup import archive, Docker as BackupDocker


@pytest.fixture(autouse=True)
def database_backend(monkeypatch):
    monkeypatch.delenv('RAYPAGE_IMAGE',raising=False)
    yield


RELEASE={'version':'0.2.0','minimum_version':'0.1.1','schema_version':4,
         'image':'ghcr.io/raydraft/raypage@sha256:'+'c'*64,'revision':'b'*40}


class Docker(BackupDocker):
    def __init__(self,fail=None,corrupt=False):
        super().__init__(fail,corrupt)
        self.info['Config']['Labels'].update({'org.opencontainers.image.version':'0.1.1','com.docker.compose.project':'fixture'})
        self.info['HostConfig']['PortBindings']={}
        self.info['Mounts'][0]['RW']=True
        self.info['Mounts'][0]['Source']='/docker/fixture'
        self.target={'Id':'sha256:next-image','Config':{'User':'10001','Healthcheck':{'Test':['CMD','true']},'Labels':{
            'org.opencontainers.image.version':'0.2.0','org.opencontainers.image.source':SOURCE,
            'org.opencontainers.image.revision':RELEASE['revision']}}}

    def inspect(self,container):
        if container==RELEASE['image']:
            return self.target
        return super().inspect(container)

    def call(self,*args,**kwargs):
        if args[0]=='exec':
            self.calls.append(args)
            if 'operator_setup_required' in args[-1]:
                return json.dumps({'operator_setup_required':getattr(self,'operator_missing',False)})
            return json.dumps({'version':'0.2.0','schema':4})
        return super().call(*args,**kwargs)


class Compose:
    def __init__(self,tmp_path,docker):
        self.docker=docker
        self.env_file=tmp_path/'.env'
        self.env_file.write_text('SECRET="fictional\nRAYPAGE_IMAGE=inside-secret\nvalue"\nRAYPAGE_IMAGE=old\n')
        self.project=tmp_path
        self.args=['compose','--project-directory',str(tmp_path),'--env-file',str(self.env_file)]
        self.calls=[]
        self.installed=False
        self.base={'name':'fixture','services':{'raypage':{'image':'old','environment':{
            'DATA_DIR':'/app/data','DATABASE_URL':'postgresql://fictional:password@db/test'},
            'volumes':[{'type':'volume','source':'archive','target':'/app/data'}],
            'networks':{'default':None}}},'volumes':{'archive':{'name':'fixture_archive'}},
            'networks':{'default':{'name':'fixture_default'}}}

    def config(self,image=None):
        result=copy.deepcopy(self.base)
        if image is None:
            image=self.env_file.read_text().split('RAYPAGE_IMAGE=')[-1].strip()
        result['services']['raypage']['image']=image
        return result

    def container(self):
        result=copy.deepcopy(self.docker.info)
        if self.installed:
            result.update(Id='new-container',Image='sha256:next-image')
        return result

    def call(self,*args,**kwargs):
        self.calls.append(args)
        if args[0]=='up':
            # At the mutation boundary there must already be a verified ZIP and journal.
            backups=list(self.project.glob('backups/before-update-*.zip'))
            assert backups and scheduled_backup.verify_backup(backups[0])==4
            assert json.loads(backups[0].with_suffix('.json').read_text())['backup_verified']
            self.installed=True
            if self.docker.fail=='install':
                raise scheduled_backup.BackupError('Fictional start failure')


def test_update_always_creates_named_backup_before_installing_and_preserves_env(tmp_path):
    docker=Docker();compose=Compose(tmp_path,docker)
    original=compose.env_file.read_text()
    result=update.install(RELEASE,compose,tmp_path/'backups')
    assert result['phase']=='complete' and result['backup_verified']
    assert Path(result['backup']).is_file()
    assert '0.1.1-to-0.2.0' in result['backup']
    assert compose.env_file.read_text().startswith(original)
    assert compose.env_file.read_text().endswith('RAYPAGE_IMAGE='+RELEASE['image']+'\n')
    assert not list((tmp_path/'backups').glob('.raypage-pending-*'))
    assert ('start','a'*64) not in docker.calls  # No write window in the old app after snapshot.
    assert docker.calls[-1]==('rm','--force','helper')


@pytest.mark.parametrize('failure,corrupt',[('backup',False),(None,True),('stop',False)])
def test_backup_failure_prevents_installation_and_recovers_old_app(tmp_path,failure,corrupt):
    docker=Docker(failure,corrupt);compose=Compose(tmp_path,docker)
    original=compose.env_file.read_text()
    with pytest.raises(scheduled_backup.BackupError):
        update.install(RELEASE,compose,tmp_path/'backups')
    assert not compose.calls
    assert ('start','a'*64) in docker.calls
    assert compose.env_file.read_text()==original


def test_failed_new_version_is_stopped_without_automatic_schema_downgrade(tmp_path):
    docker=Docker('install');compose=Compose(tmp_path,docker)
    with pytest.raises(scheduled_backup.BackupError,match='Recovery record'):
        update.install(RELEASE,compose,tmp_path/'backups')
    assert compose.installed and compose.calls[-1][0]=='stop'
    assert ('start','a'*64) not in docker.calls
    record=json.loads(next((tmp_path/'backups').glob('before-update-*.json')).read_text())
    assert record['phase']=='recovery_required' and record['backup_verified']
    assert Path(record['backup']).exists()


def test_running_backup_blocks_update_before_service_stop(tmp_path):
    docker=Docker('create');compose=Compose(tmp_path,docker)
    with pytest.raises(scheduled_backup.BackupError):
        update.install(RELEASE,compose,tmp_path/'backups')
    assert not compose.calls
    assert not any(c[0]=='stop' for c in docker.calls)


@pytest.mark.parametrize('change',['database','volume','ports','network','command'])
def test_configuration_drift_is_refused_before_backup(tmp_path,change):
    docker=Docker();compose=Compose(tmp_path,docker)
    service=compose.base['services']['raypage']
    if change=='database': service['environment']['DATABASE_URL']='postgresql://wrong/database'
    if change=='volume': compose.base['volumes']['archive']['name']='other_archive'
    if change=='ports': service['ports']=[{'target':8000,'published':'9999'}]
    if change=='network': compose.base['networks']['default']['name']='other_network'
    if change=='command': service['command']=['sleep','forever']
    with pytest.raises(scheduled_backup.BackupError):
        update.install(RELEASE,compose,tmp_path/'backups')
    assert not docker.calls and not compose.calls


def test_image_identity_mismatch_never_stops_app(tmp_path):
    docker=Docker();compose=Compose(tmp_path,docker)
    docker.target['Config']['Labels']['org.opencontainers.image.revision']='wrong'
    with pytest.raises(scheduled_backup.BackupError,match='metadata'):
        update.install(RELEASE,compose,tmp_path/'backups')
    assert not any(c[0]=='stop' for c in docker.calls)


def test_noop_and_downgrade_do_not_create_backups(tmp_path):
    docker=Docker();compose=Compose(tmp_path,docker)
    assert update.install({**RELEASE,'version':'0.1.1'},compose,tmp_path/'backups')['phase']=='current'
    with pytest.raises(scheduled_backup.BackupError,match='Downgrades'):
        update.install({**RELEASE,'version':'0.1.0'},compose,tmp_path/'backups')
    assert not (tmp_path/'backups').exists()


def test_restart_during_download_aborts_before_stop(tmp_path):
    docker=Docker();compose=Compose(tmp_path,docker)
    original=compose.container
    reads=[]
    def container():
        value=original();reads.append(True)
        if len(reads)>1: value['State']['StartedAt']='concurrent-restart'
        return value
    compose.container=container
    with pytest.raises(scheduled_backup.BackupError,match='deployment changed'):
        update.install(RELEASE,compose,tmp_path/'backups')
    assert not any(c[0]=='stop' for c in docker.calls)


@pytest.mark.parametrize('point',['helper','journal','both'])
def test_post_success_failure_keeps_verified_version_running(tmp_path,monkeypatch,point):
    docker=Docker('rm' if point in ('helper','both') else None);compose=Compose(tmp_path,docker)
    write=update.write_json
    def write_record(path,record):
        if point in ('journal','both') and record['phase']=='complete': raise OSError('fictional full disk')
        write(path,record)
    monkeypatch.setattr(update,'write_json',write_record)
    result=update.install(RELEASE,compose,tmp_path/'backups')
    assert result['phase']=='complete' and result['cleanup_warning']
    assert not any(c[0]=='stop' for c in compose.calls)
    assert ('start','a'*64) not in docker.calls
    if point=='both':
        assert 'helper cleanup failed' in result['cleanup_warning']
        assert 'final status could not be saved' in result['cleanup_warning']


def test_schema_downgrade_refused_after_backup_before_cutover(tmp_path):
    docker=Docker();compose=Compose(tmp_path,docker)
    with pytest.raises(scheduled_backup.BackupError,match='schema is newer'):
        update.install({**RELEASE,'schema_version':3},compose,tmp_path/'backups')
    assert not compose.calls
    assert ('start','a'*64) in docker.calls


def test_env_bytes_and_permissions_survive_image_selection(tmp_path):
    path=tmp_path/'.env';original=b'SECRET="fictional\r\nRAYPAGE_IMAGE=inside\r\n"\r\n'
    path.write_bytes(original);path.chmod(0o640)
    update.write_environment(path,update.environment_with_image(original,RELEASE['image']))
    assert path.read_bytes().startswith(original)
    assert path.stat().st_mode & 0o777 == 0o640


def test_retry_of_failed_target_is_not_reported_as_current(tmp_path):
    docker=Docker();compose=Compose(tmp_path,docker)
    docker.info['Config']['Labels']['org.opencontainers.image.version']='0.2.0'
    docker.info['State']['Running']=False
    with pytest.raises(scheduled_backup.BackupError,match='recovery record'):
        update.install(RELEASE,compose,tmp_path/'backups')
    assert not docker.calls


def test_unreplaceable_environment_fails_before_download_or_downtime(tmp_path,monkeypatch):
    docker=Docker();compose=Compose(tmp_path,docker)
    def denied(*args,**kwargs): raise PermissionError('fictional ownership failure')
    monkeypatch.setattr(update.os,'fchmod',denied)
    with pytest.raises(scheduled_backup.BackupError,match='ownership and permissions'):
        update.install(RELEASE,compose,tmp_path/'backups')
    assert not any(c[0] in ('pull','stop','create') for c in docker.calls) and not compose.calls
    assert not list(tmp_path.glob('.raypage-env-*'))


def test_missing_operator_warns_without_granting_rights(tmp_path,capsys):
    docker=Docker();docker.operator_missing=True;compose=Compose(tmp_path,docker)
    result=update.install(RELEASE,compose,tmp_path/'backups')
    assert result['operator_setup_required'] is True and result['phase']=='complete'
    output=capsys.readouterr().out
    assert 'No active operator' in output and 'grant-operator --email YOUR_EMAIL' in output
    assert str(compose.env_file) in output
    assert not any('grant-operator' in arg for call in docker.calls for arg in call)


def test_compose_dollar_escaping_is_decoded_for_runtime_comparison(tmp_path,monkeypatch):
    compose=update.Compose(tmp_path,tmp_path/'.env',[],Docker())
    monkeypatch.setattr(compose,'call',lambda *args,**kwargs:json.dumps({'services':{'raypage':{
        'environment':{'SMTP_PASSWORD':'a$$b$$$$c'},'volumes':[{'source':'/tmp/a$$b$$$$c'}]}}}))
    service=compose.config()['services']['raypage']
    assert service['environment']['SMTP_PASSWORD']=='a$b$$c'
    assert service['volumes'][0]['source']=='/tmp/a$b$$c'


def test_cleanup_failure_preserves_backup_failure_and_reports_no_verified_backup(tmp_path,monkeypatch):
    docker=Docker('backup');compose=Compose(tmp_path,docker)
    def denied(*args): raise PermissionError('fictional cleanup failure')
    monkeypatch.setattr(update,'remove_pending',denied)
    with pytest.raises(scheduled_backup.BackupError,match='Fictional backup failure') as error:
        update.install(RELEASE,compose,tmp_path/'backups')
    assert 'No verified backup was completed' in str(error.value)
    assert 'verified backup is retained' not in str(error.value)


def test_final_record_failure_preserves_recovery_phase_in_terminal(tmp_path,monkeypatch):
    docker=Docker('install');compose=Compose(tmp_path,docker)
    write=update.write_json
    def write_record(path,record):
        if record['phase']=='recovery_required': raise OSError('fictional full disk')
        write(path,record)
    monkeypatch.setattr(update,'write_json',write_record)
    def denied(*args): raise OSError('fictional cleanup failure')
    monkeypatch.setattr(update,'remove_pending',denied)
    with pytest.raises(scheduled_backup.BackupError,match='Recovery phase: recovery_required') as error:
        update.install(RELEASE,compose,tmp_path/'backups')
    assert 'record may be stale' in str(error.value)
    assert 'Temporary backup cleanup failed' in str(error.value)


def test_update_with_active_tunnel(tmp_path):
    docker = Docker()
    compose = Compose(tmp_path, docker)
    docker.info['NetworkSettings']['Networks']['fixture_tunnel_proxy'] = {}
    compose.base['networks']['tunnel_proxy'] = {'name': 'fixture_tunnel_proxy', 'internal': True}
    compose.base['services']['raypage']['networks']['tunnel_proxy'] = {'ipv4_address': '10.245.0.3'}
    result = update.install(RELEASE, compose, tmp_path / 'backups')
    assert result['phase'] == 'complete' and result['backup_verified']
    helper = next(args for args in docker.calls if args[0] == 'create')
    assert helper[helper.index('--network') + 1] == 'fixture_default'
