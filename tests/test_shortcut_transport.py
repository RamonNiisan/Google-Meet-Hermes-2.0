from pathlib import Path


def test_same_non_pty_transport_for_real_and_dry_run():
    script = (Path(__file__).resolve().parents[1] / 'shortcut.cmd').read_text()
    commands = [line for line in script.splitlines() if 'ssh.exe' in line.lower()]
    assert len(commands) == 1
    command, = commands
    assert ' -T ' in command and ' -t ' not in command
    assert 'StrictHostKeyChecking=yes' in command and 'BatchMode=yes' in command
    assert '--test' in script and '--dry-run' in script
    assert 'meet shortcut' in command and '%*' not in command
