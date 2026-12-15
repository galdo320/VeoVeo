"""Run with python -B testlab/windows_smoke.py on a Windows runner.

Exercise the shipped batch file in cmd.exe and Windows PowerShell 5.1. The
local executables model Docker and curl. No engine, HTTP or browser is used.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / 'Start VeoVeo.cmd'
OPEN = b'Start-Process -FilePath $url -ErrorAction Stop'
CAPTURE = b"[IO.File]::WriteAllText((Join-Path (Get-Location).Path 'opened.txt'),$url)"

# C# 5, for the compiler included with Windows PowerShell. Native executables
# preserve PowerShell's ordinary argument and exit-code semantics.
FIXTURE = r'''
using System;
using System.IO;
public static class DesktopFixture {
    public static int Main(string[] args) {
        string test = Environment.GetEnvironmentVariable("VEO_TEST");
        string port = test == "custom" ? "8899" : "8099";
        string action = String.Join(" ", args);
        const string compose = "compose -p veoveo -f compose.yaml ";
        if (!File.Exists("compose.yaml")) return 40;
        File.AppendAllText("actions.txt", action + Environment.NewLine);
        if (action == "-q --noproxy * --max-time 2 --silent http://127.0.0.1:" + port + "/") {
            if (test == "busy") { Console.WriteLine("Other app"); return 0; }
            if (!File.Exists("ready")) return 7;
            Console.WriteLine("<title>VeoVeo</title>");
            return 0;
        }
        switch (action) {
            case "compose version":
                Console.WriteLine("Docker Compose version v2");
                break;
            case "context inspect --format {{.Endpoints.docker.Host}}":
                Console.WriteLine("npipe:////./pipe/desktop");
                break;
            case "info --format {{.OSType}}":
                if (test == "stopped") return 1;
                Console.WriteLine("linux");
                break;
            case compose + "config --quiet":
                break;
            case compose + "config --environment":
                Console.WriteLine("PRIVATE=do-not-display");
                if (test == "custom") Console.WriteLine("VEOVEO_PORT=" + port);
                if (test == "bad-port") Console.WriteLine("VEOVEO_PORT=70000");
                if (test == "network") Console.WriteLine("VEOVEO_BIND=nonlocal");
                break;
            case "ps -aq --filter label=com.docker.compose.project=veoveo":
                if (test == "existing" || test == "conflict") Console.WriteLine("old");
                break;
            case "inspect --format {{json .Config.Labels}} old":
                string owner = test == "conflict" ? "elsewhere" : Environment.CurrentDirectory;
                Console.WriteLine("{\"com.docker.compose.project.working_dir\":\"" +
                                  owner.Replace("\\", "\\\\") + "\"}");
                break;
            case "volume ls -q --filter label=com.docker.compose.project=veoveo":
                if (test == "orphan") Console.WriteLine("veoveo_config");
                break;
            case compose + "up -d --build":
                if (test == "build") return 2;
                File.WriteAllText("ready", "new");
                break;
            case compose + "start":
                File.WriteAllText("ready", "existing");
                break;
            case compose + "port web 8099":
                Console.WriteLine("127.0.0.1:" + port);
                break;
            default:
                Console.Error.WriteLine("Unexpected fixture call: " + action);
                return 41;
        }
        return 0;
    }
}
'''


def staged_launcher():
    # Preserve the original physical lines, quoting, continuations and EOF.
    original = LAUNCHER.read_bytes()
    if original.count(OPEN) != 1:
        raise AssertionError('Review the browser launch action before running this test.')
    return original.replace(OPEN, CAPTURE)


def main():
    if os.name != 'nt':
        raise SystemExit('This smoke test requires a Windows runner.')
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        tools = root / 'Fixture commands'
        tools.mkdir()
        system = Path(os.environ['SystemRoot']) / 'System32'
        shell = system / 'WindowsPowerShell/v1.0/powershell.exe'
        cmd = system / 'cmd.exe'
        source = tools / 'fixture.cs'
        source.write_text(FIXTURE, encoding='ascii')
        binary = tools / 'docker.exe'
        # Keep runner environment variables and network configuration out.
        env = {key: os.environ[key] for key in (
            'SystemRoot', 'WINDIR', 'COMSPEC', 'PATHEXT', 'USERPROFILE', 'APPDATA',
            'LOCALAPPDATA', 'TEMP', 'TMP', 'ProgramFiles') if key in os.environ}
        subprocess.run([str(shell), '-NoLogo', '-NoProfile', '-NonInteractive', '-Command',
            "$ErrorActionPreference='Stop'; Add-Type -TypeDefinition "
            "([IO.File]::ReadAllText($env:FIXTURE_SOURCE)) -Language CSharp "
            "-OutputType ConsoleApplication -OutputAssembly $env:FIXTURE_OUTPUT"],
            cwd=root, env=dict(env, PATH=str(system), FIXTURE_SOURCE=str(source), FIXTURE_OUTPUT=str(binary)),
            check=True, timeout=45)
        shutil.copyfile(binary, tools / 'curl.exe')
        # Neither a real Docker CLI nor the system curl is on the child PATH.
        env['PATH'] = str(tools)
        stages = {
            'new': '', 'custom': '', 'existing': '',
            'conflict': 'Another folder', 'orphan': 'existing VeoVeo volumes',
            'bad-port': 'Set VEOVEO_PORT', 'network': 'Desktop mode uses loopback',
            'busy': 'web port is already in use', 'build': 'Check the Docker Desktop messages',
            'stopped': 'Open Docker Desktop',
        }
        for case, message in stages.items():
            folder = root / ('VeoVeo & Videos (A) ! ' + case)
            folder.mkdir()
            script = folder / LAUNCHER.name
            script.write_bytes(staged_launcher())
            (folder / 'compose.yaml').write_text('fixture', encoding='ascii')
            (folder / '.env').write_text('preserve', encoding='ascii')
            # Use cmd's own quoting rules, including /S stripping the outer pair.
            # The newline dismisses the launcher's error-only PAUSE.
            run = subprocess.run(f'"{cmd}" /D /E:ON /V:OFF /S /C ""{script}""',
                cwd=root, env=dict(env, VEO_TEST=case), input=b'\r\n',
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=95)
            output = run.stdout.decode('utf-8', errors='replace')
            trace = folder / 'actions.txt'
            calls = trace.read_text(encoding='utf-8') if trace.exists() else ''
            evidence = (case, run.returncode, output, calls)
            assert 'do-not-display' not in output and 'Unexpected fixture call' not in output, evidence
            assert (folder / '.env').read_text() == 'preserve', evidence
            opened = folder / 'opened.txt'
            if message:
                assert run.returncode != 0 and message in output and not opened.exists(), evidence
                assert ('up -d --build' in calls) == (case == 'build'), evidence
                assert 'compose.yaml start' not in calls, evidence
            else:
                assert run.returncode == 0 and opened.exists(), evidence
                port = '8899' if case == 'custom' else '8099'
                assert opened.read_text() == f'http://127.0.0.1:{port}/', evidence
                assert 'port web 8099' in calls, evidence
                assert ('compose.yaml start' in calls) == (case == 'existing'), evidence
                assert ('up -d --build' in calls) == (case != 'existing'), evidence
            print('PASS', case, flush=True)


if __name__ == '__main__':
    main()
