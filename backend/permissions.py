"""Workspace roles are independent of instance operator authority."""

ROLE_PERMISSIONS = {
    'viewer': frozenset({'documents.read', 'chat.use'}),
    'member': frozenset({'documents.read', 'chat.use', 'documents.write'}),
    'owner': frozenset({'documents.read', 'chat.use', 'documents.write', 'documents.purge', 'workspace.manage', 'audit.read'}),
}


def permits(role, permission):
    return permission in ROLE_PERMISSIONS.get(role, ())
