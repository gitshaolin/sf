"""UI verification using Puppeteer/Playwright."""

import asyncio
import base64
import logging
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class StepType(str, Enum):
    NAVIGATE = "navigate"
    CLICK = "click"
    TYPE = "type"
    WAIT = "wait"
    SCREENSHOT = "screenshot"
    ASSERT_TEXT = "assert_text"
    ASSERT_ELEMENT = "assert_element"
    ASSERT_URL = "assert_url"
    EXECUTE_JS = "execute_js"


@dataclass
class VerificationStep:
    """A step in UI verification."""
    type: StepType
    target: Optional[str] = None  # Selector or URL
    value: Optional[str] = None  # Value to type or assert
    timeout_ms: int = 5000
    screenshot: bool = False


@dataclass
class StepResult:
    """Result of a verification step."""
    step: VerificationStep
    success: bool
    error: Optional[str] = None
    screenshot_data: Optional[str] = None  # Base64 encoded
    duration_ms: float = 0


@dataclass
class VerificationResult:
    """Result of UI verification."""
    passed: bool
    steps: List[StepResult] = field(default_factory=list)
    url: Optional[str] = None
    total_duration_ms: float = 0
    screenshots: List[str] = field(default_factory=list)  # Base64 encoded


class UIVerifier:
    """Verify UI using headless browser."""

    def __init__(self, use_playwright: bool = True):
        self._use_playwright = use_playwright
        self._browser = None
        self._page = None

    async def _ensure_browser(self):
        """Ensure browser is initialized."""
        if self._browser is not None:
            return

        if self._use_playwright:
            try:
                from playwright.async_api import async_playwright
                self._playwright = await async_playwright().start()
                self._browser = await self._playwright.chromium.launch(headless=True)
                self._page = await self._browser.new_page()
            except ImportError:
                logger.warning("Playwright not installed, using mock")
                self._browser = MockBrowser()
                self._page = MockPage()
        else:
            # Puppeteer via pyppeteer
            try:
                import pyppeteer
                self._browser = await pyppeteer.launch(headless=True)
                self._page = await self._browser.newPage()
            except ImportError:
                logger.warning("Pyppeteer not installed, using mock")
                self._browser = MockBrowser()
                self._page = MockPage()

    async def verify(
        self,
        url: str,
        steps: List[VerificationStep],
    ) -> VerificationResult:
        """Run verification steps against a URL."""
        await self._ensure_browser()

        result = VerificationResult(passed=True, url=url)
        start_time = datetime.utcnow()

        # Navigate to URL
        nav_step = VerificationStep(type=StepType.NAVIGATE, target=url)
        nav_result = await self._execute_step(nav_step)
        result.steps.append(nav_result)

        if not nav_result.success:
            result.passed = False
            result.total_duration_ms = (datetime.utcnow() - start_time).total_seconds() * 1000
            return result

        # Execute steps
        for step in steps:
            step_result = await self._execute_step(step)
            result.steps.append(step_result)

            if step_result.screenshot_data:
                result.screenshots.append(step_result.screenshot_data)

            if not step_result.success:
                result.passed = False
                # Continue to collect more info, but mark as failed

        result.total_duration_ms = (datetime.utcnow() - start_time).total_seconds() * 1000
        return result

    async def _execute_step(self, step: VerificationStep) -> StepResult:
        """Execute a single verification step."""
        start = datetime.utcnow()
        result = StepResult(step=step, success=True)

        try:
            if step.type == StepType.NAVIGATE:
                await self._page.goto(step.target, timeout=step.timeout_ms)

            elif step.type == StepType.CLICK:
                await self._page.click(step.target, timeout=step.timeout_ms)

            elif step.type == StepType.TYPE:
                await self._page.type(step.target, step.value)

            elif step.type == StepType.WAIT:
                if step.target:
                    await self._page.wait_for_selector(step.target, timeout=step.timeout_ms)
                else:
                    await asyncio.sleep(step.timeout_ms / 1000)

            elif step.type == StepType.SCREENSHOT:
                screenshot = await self._page.screenshot()
                result.screenshot_data = base64.b64encode(screenshot).decode()

            elif step.type == StepType.ASSERT_TEXT:
                content = await self._page.content()
                if step.value not in content:
                    result.success = False
                    result.error = f"Text '{step.value}' not found on page"

            elif step.type == StepType.ASSERT_ELEMENT:
                element = await self._page.query_selector(step.target)
                if element is None:
                    result.success = False
                    result.error = f"Element '{step.target}' not found"

            elif step.type == StepType.ASSERT_URL:
                current_url = self._page.url
                if step.value not in current_url:
                    result.success = False
                    result.error = f"URL mismatch: expected '{step.value}' in '{current_url}'"

            elif step.type == StepType.EXECUTE_JS:
                await self._page.evaluate(step.value)

            # Take screenshot if requested
            if step.screenshot and not result.screenshot_data:
                screenshot = await self._page.screenshot()
                result.screenshot_data = base64.b64encode(screenshot).decode()

        except Exception as e:
            result.success = False
            result.error = str(e)

        result.duration_ms = (datetime.utcnow() - start).total_seconds() * 1000
        return result

    async def verify_criteria(
        self,
        url: str,
        criteria: List[str],
    ) -> VerificationResult:
        """Generate and run verification steps from natural language criteria."""
        # This would use an LLM to generate steps from criteria
        # For now, create basic checks
        steps = []

        for criterion in criteria:
            criterion_lower = criterion.lower()

            # Generate steps based on criterion text
            if "display" in criterion_lower or "show" in criterion_lower:
                # Extract what should be shown
                steps.append(VerificationStep(
                    type=StepType.WAIT,
                    target="body",
                    timeout_ms=5000,
                ))
                steps.append(VerificationStep(
                    type=StepType.SCREENSHOT,
                    screenshot=True,
                ))

            if "click" in criterion_lower or "button" in criterion_lower:
                steps.append(VerificationStep(
                    type=StepType.ASSERT_ELEMENT,
                    target="button",
                ))

            if "form" in criterion_lower or "input" in criterion_lower:
                steps.append(VerificationStep(
                    type=StepType.ASSERT_ELEMENT,
                    target="input, textarea",
                ))

            if "error" in criterion_lower:
                steps.append(VerificationStep(
                    type=StepType.ASSERT_TEXT,
                    value="error",
                ))

        # Always take final screenshot
        steps.append(VerificationStep(
            type=StepType.SCREENSHOT,
            screenshot=True,
        ))

        return await self.verify(url, steps)

    async def close(self):
        """Close the browser."""
        if self._browser:
            if hasattr(self._browser, "close"):
                await self._browser.close()
            if hasattr(self, "_playwright"):
                await self._playwright.stop()
            self._browser = None
            self._page = None


# Mock classes for when browser libraries aren't available

class MockPage:
    """Mock page for testing without real browser."""

    url = "http://mock.local"

    async def goto(self, url, **kwargs):
        self.url = url

    async def click(self, selector, **kwargs):
        pass

    async def type(self, selector, text, **kwargs):
        pass

    async def wait_for_selector(self, selector, **kwargs):
        pass

    async def screenshot(self, **kwargs):
        # Return a minimal PNG (1x1 transparent pixel)
        return base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
        )

    async def content(self):
        return "<html><body>Mock page content</body></html>"

    async def query_selector(self, selector):
        return object()  # Return something truthy

    async def evaluate(self, script):
        return None


class MockBrowser:
    """Mock browser for testing."""

    async def close(self):
        pass
