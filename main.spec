import os

datas = []
for _secret in ('credentials.json', 'curseforge_key.txt'):
    if os.path.exists(_secret):
        datas.append((_secret, '.'))

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=[
        'requests',
        'minecraft_launcher_lib',
        'launch_flow',
        'join_pack',
        'installed_mods',
        'mod_compat',
        'PySide6.QtNetwork',
        'PySide6.QtMultimedia',
        'runtime_provisioner',
        'settings_page',
        'server_console',
        'server_pages',
        'server_lifecycle',
        'server_content',
        'version_info',
        'profile_store',
        'server_instance', 'client_mod_names',
        'backup_manager',
        'sound_manager',
        'particle_overlay',
        'theme_manager',
        'engine_installer',
        'launch_pipeline',
        'server_console_parser',
        'auth_vault',
        'server_process_coordinator',
        'content_browser',
        'profile_dialogs',
        'curseforge_api',
        'crash_analyzer',
        'playit_agent',
        'java_provisioner',
        'prism_instance_importer',
        'prism_meta_provider',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'PySide6.QtWebEngineWidgets',
        'PySide6.QtWebEngineCore',
        'PySide6.QtWebEngineQuick',
    ],
    noarchive=False,
    optimize=0,
)
# The Google library brings 612 service descriptions (111 MB); the backup uses only Drive's.
a.datas = [d for d in a.datas if 'discovery_cache' not in d[0] or d[0].endswith('drive.v3.json')]
# Qt Virtual Keyboard is GPL-only (the rest of Qt here is LGPL); the launcher does not use it.
a.binaries = [b for b in a.binaries if 'virtualkeyboard' not in b[0].lower()]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='main',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['vega_icon.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='main',
)
