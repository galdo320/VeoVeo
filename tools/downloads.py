"""User-facing GitHub labels. Stable URLs and signed file inventories use the original names."""
import re

# The three first-install kits move together. A signed dashboard update can
# ship independently without creating new installer files or breaking links.
INSTALLER_VERSION = '0.9.22'
INSTALLER_BUILD = '0046'


def asset_label(name, version):
    """Choose a single unambiguous label for every file in a recorder release."""
    if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', version):
        raise ValueError('Invalid release version.')
    labels = {
        f'VeoVeo-{version}-macOS-universal.zip': 'macOS.zip',
        f'VeoVeo-Windows-{version}.zip': 'Windows (Docker).zip',
        f'VeoVeo-Mac-{version}.zip': 'macOS (Docker).zip',
        f'VeoVeo-Synology-{version}.zip': 'Synology (Container Manager).zip',
        f'VeoVeo-App-{version}.zip': 'Recorder update.zip',
        f'VeoVeo-App-{version}.zip.sig': 'Recorder update.zip.sig',
        f'VeoVeo-App-{version}.pub.pem': 'Update public key.pem',
        f'VeoVeo-{version}-macOS-media-sources.zip': 'macOS media sources.zip',
        f'VeoVeo-Synology-Sources-{version}.tar': 'Synology sources.tar',
        'VeoVeo-Synology-Setup.html': 'Synology setup guide.html',
        'VeoVeo-Demo.html': 'Demo.html',
        'Verify-VeoVeo.html': 'Installer verification.html',
        'SHA256SUMS.txt': 'Checksums.txt',
    }
    for component, title in (('GemmaRuntime', 'Gemma runtime'), ('TSVerify', 'Tailscale verifier'),
                             ('Tailscale', 'Tailscale'), ('Writer', 'Recording writer')):
        labels[f'VeoVeo-{component}-Notices.txt'] = f'{title} notices.txt'
        for cpu in (('amd64', 'arm64') if component == 'Writer' else ('amd64',)):
            labels[f'VeoVeo-{component}-{version}-linux-{cpu}.gz'] = f'{title} (Linux {cpu}).gz'
    spk = re.fullmatch(rf'VeoVeo-{re.escape(version)}-[0-9]{{4}}-x86_64\.spk(\.sig|\.sha256)?', name)
    if spk:
        title = 'Synology.spk' + (spk[1] or '')
    elif name in labels:
        title = labels[name]
    else:
        raise ValueError('Release file has no download label.')
    return f'VeoVeo {version} - {title}'


def download_table(version, spk):
    """Generate the three main downloads, independently of technical asset order."""
    if asset_label(spk, version) != f'VeoVeo {version} - Synology.spk':
        raise ValueError('Expected a Synology installer.')
    url = f'https://github.com/galdo320/VeoVeo/releases/download/v{version}/'
    rows = [
        ('Synology', spk, 'x86-64 NAS with Container Manager'),
        ('Mac', f'VeoVeo-{version}-macOS-universal.zip', 'Intel or Apple silicon'),
        ('Windows', f'VeoVeo-Windows-{version}.zip', 'Docker Desktop'),
    ]
    return '\n'.join([
        '| Recorder | Download | Platform |',
        '| :--- | :--- | :--- |',
        *(f'| **{platform}** | [{asset_label(name, version)}]({url}{name}) | {hint} |'
          for platform, name, hint in rows),
    ])


def format_notes(notes, version, spk):
    """Keep compatibility files separate from the three choices for a new recorder."""
    table = download_table(version, spk)
    site = 'https://github.com/galdo320/VeoVeo'
    intro = (f'**[Get the installers]({site}/releases/tag/v{version}-downloads)** '
             'for a new recorder. On an existing Synology package, use **Settings → Updates**. '
             'Recording pauses briefly during the update.')
    if notes.startswith(intro) and table in notes:
        return notes
    return '\n\n'.join([
        intro,
        '<details>\n<summary>Release notes and upgrade instructions</summary>',
        notes.strip(),
        '</details>',
        '<details>\n<summary>Original filenames for checksum verification</summary>',
        'The installer downloads contain identical bytes. The updater and checksum list use these original names.',
        table,
        '</details>',
    ]) + '\n'
