"""Static analysis for code verification."""

import asyncio
import tempfile
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass
class Issue:
    """A code issue found during analysis."""
    severity: Severity
    message: str
    file: Optional[str] = None
    line: Optional[int] = None
    column: Optional[int] = None
    rule: Optional[str] = None
    tool: str = "unknown"


@dataclass
class AnalysisResult:
    """Result of static analysis."""
    passed: bool
    issues: List[Issue] = field(default_factory=list)
    metrics: Dict[str, Any] = field(default_factory=dict)

    @property
    def error_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == Severity.ERROR)

    @property
    def warning_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == Severity.WARNING)


class StaticAnalyzer:
    """Run static analysis on code."""

    ANALYZERS = {
        "python": ["ruff", "mypy", "bandit"],
        "javascript": ["eslint"],
        "typescript": ["eslint", "tsc"],
        "rust": ["clippy"],
        "go": ["go vet", "staticcheck"],
    }

    def __init__(self):
        self._available_tools: Dict[str, bool] = {}

    async def check_tool_available(self, tool: str) -> bool:
        """Check if a tool is available."""
        if tool in self._available_tools:
            return self._available_tools[tool]

        try:
            proc = await asyncio.create_subprocess_exec(
                tool, "--version",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.wait()
            self._available_tools[tool] = proc.returncode == 0
        except Exception:
            self._available_tools[tool] = False

        return self._available_tools[tool]

    async def analyze(
        self,
        code: str,
        language: str,
        filename: str = "main",
    ) -> AnalysisResult:
        """Run static analysis on code."""
        issues = []
        metrics = {}

        # Create temp file
        ext = {
            "python": ".py",
            "javascript": ".js",
            "typescript": ".ts",
            "rust": ".rs",
            "go": ".go",
        }.get(language, ".txt")

        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix=ext,
            delete=False,
        ) as f:
            f.write(code)
            filepath = f.name

        try:
            # Run appropriate analyzers
            analyzers = self.ANALYZERS.get(language, [])

            for analyzer in analyzers:
                tool_name = analyzer.split()[0]
                if not await self.check_tool_available(tool_name):
                    continue

                tool_issues = await self._run_analyzer(
                    analyzer, filepath, language
                )
                issues.extend(tool_issues)

            # Calculate metrics
            metrics["lines_of_code"] = len(code.splitlines())
            metrics["characters"] = len(code)
            metrics["analyzers_run"] = len([
                a for a in analyzers
                if await self.check_tool_available(a.split()[0])
            ])

        finally:
            # Cleanup
            Path(filepath).unlink(missing_ok=True)

        # Determine if passed
        passed = all(i.severity != Severity.ERROR for i in issues)

        return AnalysisResult(
            passed=passed,
            issues=issues,
            metrics=metrics,
        )

    async def _run_analyzer(
        self,
        analyzer: str,
        filepath: str,
        language: str,
    ) -> List[Issue]:
        """Run a specific analyzer."""
        issues = []

        if analyzer == "ruff":
            issues = await self._run_ruff(filepath)
        elif analyzer == "mypy":
            issues = await self._run_mypy(filepath)
        elif analyzer == "bandit":
            issues = await self._run_bandit(filepath)
        elif analyzer == "eslint":
            issues = await self._run_eslint(filepath)
        elif analyzer == "tsc":
            issues = await self._run_tsc(filepath)

        return issues

    async def _run_ruff(self, filepath: str) -> List[Issue]:
        """Run ruff linter."""
        issues = []
        try:
            proc = await asyncio.create_subprocess_exec(
                "ruff", "check", "--output-format=json", filepath,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await proc.communicate()

            import json
            results = json.loads(stdout.decode())
            for r in results:
                issues.append(Issue(
                    severity=Severity.WARNING if r.get("fix") else Severity.ERROR,
                    message=r.get("message", ""),
                    file=r.get("filename"),
                    line=r.get("location", {}).get("row"),
                    column=r.get("location", {}).get("column"),
                    rule=r.get("code"),
                    tool="ruff",
                ))
        except Exception:
            pass
        return issues

    async def _run_mypy(self, filepath: str) -> List[Issue]:
        """Run mypy type checker."""
        issues = []
        try:
            proc = await asyncio.create_subprocess_exec(
                "mypy", "--no-error-summary", "--show-column-numbers", filepath,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await proc.communicate()

            for line in stdout.decode().splitlines():
                if ": error:" in line or ": warning:" in line:
                    parts = line.split(":", 4)
                    if len(parts) >= 5:
                        severity = Severity.ERROR if "error" in parts[3] else Severity.WARNING
                        issues.append(Issue(
                            severity=severity,
                            message=parts[4].strip(),
                            file=parts[0],
                            line=int(parts[1]) if parts[1].isdigit() else None,
                            column=int(parts[2]) if parts[2].isdigit() else None,
                            tool="mypy",
                        ))
        except Exception:
            pass
        return issues

    async def _run_bandit(self, filepath: str) -> List[Issue]:
        """Run bandit security scanner."""
        issues = []
        try:
            proc = await asyncio.create_subprocess_exec(
                "bandit", "-f", "json", filepath,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await proc.communicate()

            import json
            results = json.loads(stdout.decode())
            for r in results.get("results", []):
                severity_map = {
                    "HIGH": Severity.ERROR,
                    "MEDIUM": Severity.WARNING,
                    "LOW": Severity.INFO,
                }
                issues.append(Issue(
                    severity=severity_map.get(r.get("severity"), Severity.WARNING),
                    message=r.get("issue_text", ""),
                    file=r.get("filename"),
                    line=r.get("line_number"),
                    rule=r.get("test_id"),
                    tool="bandit",
                ))
        except Exception:
            pass
        return issues

    async def _run_eslint(self, filepath: str) -> List[Issue]:
        """Run ESLint."""
        issues = []
        try:
            proc = await asyncio.create_subprocess_exec(
                "eslint", "-f", "json", filepath,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await proc.communicate()

            import json
            results = json.loads(stdout.decode())
            for file_result in results:
                for msg in file_result.get("messages", []):
                    severity = Severity.ERROR if msg.get("severity") == 2 else Severity.WARNING
                    issues.append(Issue(
                        severity=severity,
                        message=msg.get("message", ""),
                        file=file_result.get("filePath"),
                        line=msg.get("line"),
                        column=msg.get("column"),
                        rule=msg.get("ruleId"),
                        tool="eslint",
                    ))
        except Exception:
            pass
        return issues

    async def _run_tsc(self, filepath: str) -> List[Issue]:
        """Run TypeScript compiler for type checking."""
        issues = []
        try:
            proc = await asyncio.create_subprocess_exec(
                "tsc", "--noEmit", filepath,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr = await proc.communicate()

            for line in stderr.decode().splitlines():
                if "error TS" in line:
                    issues.append(Issue(
                        severity=Severity.ERROR,
                        message=line,
                        tool="tsc",
                    ))
        except Exception:
            pass
        return issues

    async def analyze_directory(
        self,
        directory: str | Path,
    ) -> Dict[str, AnalysisResult]:
        """Analyze all code files in a directory."""
        results = {}
        directory = Path(directory)

        # Find all code files
        patterns = ["**/*.py", "**/*.js", "**/*.ts", "**/*.rs", "**/*.go"]
        for pattern in patterns:
            for filepath in directory.glob(pattern):
                if filepath.is_file():
                    code = filepath.read_text()
                    ext = filepath.suffix
                    lang_map = {
                        ".py": "python",
                        ".js": "javascript",
                        ".ts": "typescript",
                        ".rs": "rust",
                        ".go": "go",
                    }
                    language = lang_map.get(ext, "unknown")
                    result = await self.analyze(code, language, filepath.name)
                    results[str(filepath)] = result

        return results
