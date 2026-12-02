"""Startup schema gate, fresh-volume install, and narrow empty feature-table repair."""
import json
import os
import sys
from pathlib import Path

# Exactly six V2 extension tables; CE native tables remain independent.
# Table existence alone previously enabled an incompatible Guard on every upload.
COLUMNS = {
    'cf_repo_feature': 'repo_id feature',
    'cf_sso_group_map': 'provider subject_type namespace external_id group_id',
    'cf_dir_acl': 'repo_id path_hash path subject_type provider namespace external_id permission inherit share_mode revision',
    'cf_edit_guard': 'repo_id path_hash path guard_id generation owner_uid owner_native_user terminal_type terminal_name checkout_ip proof_digest base_file_id lease_expires_at created_at updated_at',
    'cf_file_protection': 'repo_id path_hash path file_id entry_type protected_by protected_at',
    'cf_audit_event': 'id repo_id object_type object_id operation operator source before after source_path target_path path_hash commit_id result failure_reason occurred_at',
}
INDEXES = {
    'cf_file_protection': {'PRIMARY': (0, ('repo_id','path_hash')),
        'cf_file_protection_prefix': (1, ('repo_id','path'))},
    'cf_repo_feature': {'PRIMARY': (0, ('repo_id','feature'))},
    'cf_sso_group_map': {'PRIMARY': (0, ('provider','subject_type','namespace','external_id')), 'sso_native_group': (0, ('group_id',))},
    'cf_dir_acl': {'PRIMARY': (0, ('repo_id','path_hash','subject_type','provider','namespace','external_id')),
                   'acl_shared_subject': (1, ('provider','subject_type','namespace','external_id','share_mode','repo_id'))},
    'cf_edit_guard': {'PRIMARY': (0, ('repo_id','path_hash')), 'cf_edit_guard_id': (0, ('guard_id',)),
                      'cf_edit_guard_active': (1, ('repo_id','guard_id')), 'cf_edit_guard_owner': (1, ('owner_uid','guard_id'))},
    'cf_audit_event': {'PRIMARY': (0, ('id',)),
        'cf_audit_repo_time': (1, ('repo_id','occurred_at','id')),
        'cf_audit_path_time': (1, ('repo_id','path_hash','occurred_at','id'))},
}


def verify_v2_schema(connection, checkout_enabled=False):
    """Check the installed core contract without CREATE, ALTER, DML or repair.

    This is a startup gate, not a replacement for release SQL/data validation.
    All six tables are installed in every new V2 deployment. Checkout runtime
    activation is independent from the existence of the Guard table.
    """
    with connection.cursor() as cursor:
        # Unknown extension tables cannot become implicit runtime dependencies.
        cursor.execute("SELECT TABLE_NAME FROM information_schema.TABLES "
                       "WHERE TABLE_SCHEMA=DATABASE() AND LOWER(LEFT(TABLE_NAME,2))='cf'")
        installed = {row[0] for row in cursor.fetchall()}
        if installed != set(COLUMNS):
            raise ValueError('runtime database contains missing core or unapproved CloudFile tables')
        for table, names in COLUMNS.items():
            cursor.execute('SELECT ENGINE,TABLE_COLLATION FROM information_schema.TABLES '
                           'WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s', (table,))
            if cursor.fetchall() != (('InnoDB', 'utf8mb4_bin'),):
                raise ValueError('core table engine/collation mismatch')
            cursor.execute('SELECT COLUMN_NAME,DATA_TYPE,CHARACTER_MAXIMUM_LENGTH '
                           'FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s', (table,))
            columns = {name: (kind, length) for name, kind, length in cursor.fetchall()}
            if set(columns) != set(names.split()):
                raise ValueError('core column layout mismatch')
            if table in ('cf_dir_acl', 'cf_edit_guard', 'cf_file_protection') and columns['path_hash'] != ('binary', 32):
                raise ValueError('core path hash must be BINARY(32)')
            if table == 'cf_audit_event' and columns['path_hash'] != ('binary', 32):
                raise ValueError('audit path hash must be BINARY(32)')
            if table == 'cf_sso_group_map' and columns['group_id'][0] != 'bigint':
                raise ValueError('native group identity must be BIGINT')
            cursor.execute('SELECT INDEX_NAME,NON_UNIQUE,SEQ_IN_INDEX,COLUMN_NAME,SUB_PART '
                           'FROM information_schema.STATISTICS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s '
                           'ORDER BY INDEX_NAME,SEQ_IN_INDEX', (table,))
            indexes = {}
            for name, non_unique, sequence, column, prefix in cursor.fetchall():
                unique, parts = indexes.setdefault(name, (non_unique, []))
                if prefix != (191 if table == 'cf_file_protection' and name == 'cf_file_protection_prefix' and column == 'path' else None) or unique != non_unique or sequence != len(parts) + 1:
                    raise ValueError('core index contract mismatch')
                parts.append(column)
            actual = {name: (unique, tuple(parts)) for name, (unique, parts) in indexes.items()}
            if any(actual.get(name) != value for name, value in INDEXES[table].items()):
                raise ValueError('required core index missing or changed')


# Written only for a volume without seafile-data; it authorizes one-time
# initialization and is removed after a verified install.
MARKER_NAME = '.cloudfile-schema-init-pending'


def _checkout_enabled(environment):
    """Parse the explicit Checkout switch; an invalid value must not guess."""
    requested = str(environment.get('CF_ENABLE_CHECKOUT', 'false')).lower()
    if requested not in ('true', 'false'):
        raise ValueError('invalid Checkout setting')
    return requested == 'true'


def _connect(environment):
    import pymysql
    return pymysql.connect(
        host=environment['SEAFILE_MYSQL_DB_HOST'],
        port=int(environment.get('SEAFILE_MYSQL_DB_PORT', '3306')),
        user=environment.get('SEAFILE_MYSQL_DB_USER', 'seafile'),
        password=environment['SEAFILE_MYSQL_DB_PASSWORD'],
        database=environment.get('SEAFILE_MYSQL_DB_SEAFILE_DB_NAME', 'seafile_db'),
        charset='utf8mb4', autocommit=True, connect_timeout=5, read_timeout=10,
    )


def inspect_v2_schema(connection, checkout_enabled=False):
    """Classify an installed database without writes, migrations or failures.

    Inspects current six-table structure without writes. No legacy
    layout recognition, fallback, upgrade or repair is performed.
    """
    report = {
        'status': 'current',
        'checkout_enabled': bool(checkout_enabled),
        'tables': {},
        'extra_tables': [],
    }
    with connection.cursor() as cursor:
        cursor.execute("SELECT TABLE_NAME FROM information_schema.TABLES "
                       "WHERE TABLE_SCHEMA=DATABASE() AND LOWER(LEFT(TABLE_NAME,2))='cf'")
        installed = {row[0] for row in cursor.fetchall()}
        report['extra_tables'] = sorted(installed - set(COLUMNS))
        required = set(COLUMNS)
        for table, names in COLUMNS.items():
            if table not in installed:
                report['tables'][table] = 'missing'
                continue
            cursor.execute('SELECT COLUMN_NAME,DATA_TYPE,CHARACTER_MAXIMUM_LENGTH '
                           'FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s', (table,))
            columns = {name: (kind, length) for name, kind, length in cursor.fetchall()}
            report['tables'][table] = _classify_table(cursor, table, columns, names)
    report['status'] = _overall_status(report, required)
    return report


def _classify_table(cursor, table, columns, expected_names):
    """Return current or incompatible for one installed V2 table."""
    # Same contract checks as the startup gate, but drift is reported instead
    # of raised so a diagnostic run never looks like a failed deployment.
    defects = []
    if set(columns) != set(expected_names.split()):
        defects.append('columns')
    if table in ('cf_dir_acl', 'cf_edit_guard', 'cf_file_protection') and columns.get('path_hash') != ('binary', 32):
        defects.append('path_hash')
    if table == 'cf_audit_event' and columns.get('path_hash') != ('binary', 32):
        defects.append('path_hash')
    if table == 'cf_sso_group_map' and columns.get('group_id', ('',))[0] != 'bigint':
        defects.append('group_id')
    cursor.execute('SELECT ENGINE,TABLE_COLLATION FROM information_schema.TABLES '
                   'WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s', (table,))
    if cursor.fetchall() != (('InnoDB', 'utf8mb4_bin'),):
        defects.append('engine')
    cursor.execute('SELECT INDEX_NAME,NON_UNIQUE,SEQ_IN_INDEX,COLUMN_NAME,SUB_PART '
                   'FROM information_schema.STATISTICS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s '
                   'ORDER BY INDEX_NAME,SEQ_IN_INDEX', (table,))
    indexes = {}
    for name, non_unique, sequence, column, prefix in cursor.fetchall():
        unique, parts = indexes.setdefault(name, (non_unique, []))
        if prefix != (191 if table == 'cf_file_protection' and name == 'cf_file_protection_prefix' and column == 'path' else None) or unique != non_unique or sequence != len(parts) + 1:
            defects.append('index_shape')
            continue
        parts.append(column)
    actual = {name: (unique, tuple(parts)) for name, (unique, parts) in indexes.items()}
    if any(actual.get(name) != value for name, value in INDEXES[table].items()):
        defects.append('index')
    if not defects:
        return 'current'
    return 'incompatible'


def _overall_status(report, required):
    """Collapse per-table states into one operator-facing status."""
    states = [report['tables'][table] for table in sorted(required)]
    if all(state == 'current' for state in states) and not report['extra_tables']:
        return 'current'
    if all(state == 'missing' for state in states):
        return 'missing'
    if 'incompatible' in states:
        return 'incompatible'
    return 'mixed'


def prepare_fresh_schema(shared_dir, environment=None):
    """Mark a genuinely new Seafile volume for one-time six-table setup."""
    shared_dir = Path(shared_dir)
    marker = shared_dir / MARKER_NAME
    if marker.exists() or (shared_dir / 'seafile-data').exists():
        return marker
    marker.write_text(json.dumps({'new_volume': True}), encoding='utf-8')
    info = marker.stat()
    marker.write_text(json.dumps({'new_volume': True, 'dev': info.st_dev, 'ino': info.st_ino}), encoding='utf-8')
    marker.chmod(0o600)
    return marker


def _fresh_plan(marker):
    """Read and validate the recorded initialization plan.

    A missing identity or foreign inode must never authorize initialization.
    """
    try:
        plan = json.loads(Path(marker).read_text(encoding='utf-8'))
        stat = Path(marker).stat()
    except Exception:
        raise RuntimeError('CloudFile V2 initialization marker is unreadable; inspect cf_* tables before retry') from None
    if (not isinstance(plan, dict) or plan.get('new_volume') is not True
            or (plan.get('dev'), plan.get('ino')) != (stat.st_dev, stat.st_ino)):
        raise RuntimeError('CloudFile V2 initialization marker is stale or belongs to another volume; '
                           'inspect cf_* tables and remove the marker only after review')
    return plan


def initialize_fresh_schema(marker, installdir, environment=None):
    """Create the reviewed V2 tables once for a new volume.

    Install exactly six tables only on a new Seafile volume. No legacy
    layouts are recognized, upgraded or migrated. The marker is removed only
    after verified installation; a failed attempt remains available for retry.
    """
    marker = Path(marker)
    if not marker.exists():
        return False
    _fresh_plan(marker)
    connection = None
    try:
        sql_dir = Path(installdir) / 'sql' / 'mysql'
        ddl = (sql_dir / 'cloudfile-v2.sql').read_text()
        audit_ddl = (sql_dir / 'cloudfile-v2-audit.sql').read_text()
        edit_ddl = (sql_dir / 'cloudfile-v2-edit.sql').read_text()
        protection_ddl = (sql_dir / 'cloudfile-v2-protection.sql').read_text()
        sys.path.insert(0, str(Path(installdir) / 'seahub'))
        try:
            from cloudfile_ext.v2.schema import FreshSchema
        finally:
            sys.path.pop(0)
        connection = _connect(environment or os.environ)
        FreshSchema(connection, ddl, edit_ddl=edit_ddl, audit_ddl=audit_ddl, protection_ddl=protection_ddl).install()
        marker.unlink()
        return True
    except Exception:
        # Driver/schema errors may embed credentials or row values.
        raise RuntimeError('CloudFile V2 fresh schema initialization failed; '
                           'inspect existing cf_* tables before retry') from None
    finally:
        if connection is not None:
            connection.close()


def _complete_repo_feature_schema(connection, installdir):
    """Complete only an otherwise exact current schema under the schema lock."""
    report = inspect_v2_schema(connection)
    expected = {name: ('missing' if name == 'cf_repo_feature' else 'current')
                for name in COLUMNS}
    # Another starter may have completed the table after our outer read.
    if report['status'] == 'current':
        verify_v2_schema(connection)
        return
    if report['extra_tables'] or report['tables'] != expected:
        raise ValueError('not an eligible repo feature upgrade')
    sql_dir = Path(installdir) / 'sql' / 'mysql'
    sys.path.insert(0, str(Path(installdir) / 'seahub'))
    try:
        from cloudfile_ext.v2.schema import FreshSchema, database_lock
    finally:
        sys.path.pop(0)
    schema = FreshSchema(connection, (sql_dir / 'cloudfile-v2.sql').read_text(),
                         edit_ddl=(sql_dir / 'cloudfile-v2-edit.sql').read_text(),
                         audit_ddl=(sql_dir / 'cloudfile-v2-audit.sql').read_text(),
                         protection_ddl=(sql_dir / 'cloudfile-v2-protection.sql').read_text())
    with database_lock(connection, 'schema'):
        # Recheck after acquiring the shared lock, including unapproved cf tables.
        report = inspect_v2_schema(connection)
        if report['status'] == 'current':
            schema.verify()
            return
        if report['extra_tables'] or report['tables'] != expected:
            raise ValueError('schema changed during upgrade')
        with connection.cursor() as cursor:
            if schema._tables(cursor) != schema.tables - {'cf_repo_feature'}:
                raise ValueError('schema changed during upgrade')
            for name in sorted(schema.tables - {'cf_repo_feature'}):
                schema._verify_one(cursor, name)
            # A new empty feature table must not disable an existing safeguard.
            cursor.execute('SELECT 1 FROM cf_file_protection LIMIT 1')
            if cursor.fetchone():
                raise ValueError('existing protection requires explicit safe disposition')
            cursor.execute('SELECT 1 FROM cf_edit_guard WHERE lease_expires_at > UTC_TIMESTAMP(6) LIMIT 1')
            if cursor.fetchone():
                raise ValueError('active Guard requires explicit safe disposition')
            cursor.execute(schema.ddl['cf_repo_feature'])
        schema.verify()
        verify_v2_schema(connection)


def verify_development_schema(installdir=None, environment=None):
    """Verify startup schema; complete only the reviewed missing feature table."""
    environment = os.environ if environment is None else environment
    connection = None
    try:
        connection = _connect(environment)
        checkout = _checkout_enabled(environment)
        report = inspect_v2_schema(connection, checkout_enabled=checkout)
        if report['status'] != 'current':
            _complete_repo_feature_schema(connection, installdir)
        verify_v2_schema(connection, checkout_enabled=checkout)
    except Exception:
        # Other layouts require an explicit offline operator action.
        raise RuntimeError('CloudFile V2 six-table schema mismatch: stop writers; migrate legacy cf_library_storage with tools/migrate/repo-features.py, migrate an old protection schema separately, or inspect table drift before startup') from None
    finally:
        if connection is not None:
            connection.close()
