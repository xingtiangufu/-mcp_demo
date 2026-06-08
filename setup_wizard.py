from __future__ import annotations

from pathlib import Path

from dotenv import dotenv_values, load_dotenv
from qt_compat import (
    DIALOG_ACCEPTED,
    QT_ALIGN_RIGHT,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
    dialog_exec,
)


DEFAULT_BASE_URL = "https://open.bigmodel.cn/api/paas/v4"
DEFAULT_MODEL_NAME = "glm-4-flash"
PLACEHOLDER_KEYS = {
    "",
    "your_api_key_here",
    "replace_me",
    "api_key_here",
}


def _clean_value(value: str | None) -> str:
    return str(value or "").strip().strip("'").strip('"')


def _load_env_values(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values = dotenv_values(path)
    return {str(key): _clean_value(value) for key, value in values.items() if key}


def _is_placeholder_api_key(api_key: str, base_dir: Path) -> bool:
    normalized = _clean_value(api_key).lower()
    if normalized in PLACEHOLDER_KEYS:
        return True
    if "your_api_key" in normalized:
        return True
    example_values = _load_env_values(base_dir / ".env.example")
    example_key = _clean_value(example_values.get("API_KEY"))
    if example_key and _clean_value(api_key) == example_key:
        return True
    return False


class SetupWizard(QDialog):
    def __init__(self, base_dir: Path) -> None:
        super().__init__()
        self.base_dir = Path(base_dir)
        self.env_path = self.base_dir / ".env"
        self.setWindowTitle("Assistant Setup")
        self.setModal(True)
        self.resize(520, 260)

        env_values = _load_env_values(self.env_path)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(16)

        title = QLabel("首次启动配置")
        title.setStyleSheet("font-size: 18px; font-weight: 600;")
        layout.addWidget(title)

        desc = QLabel("请先填写 API Key。保存后会自动写入项目根目录下的 .env 文件。")
        desc.setWordWrap(True)
        desc.setStyleSheet("color: #555;")
        layout.addWidget(desc)

        form = QFormLayout()
        form.setLabelAlignment(QT_ALIGN_RIGHT)
        form.setSpacing(12)

        self.api_key_input = QLineEdit(_clean_value(env_values.get("API_KEY")))
        self.api_key_input.setPlaceholderText("请输入 API Key")
        self.api_key_input.setEchoMode(QLineEdit.EchoMode.Password)

        self.show_key_checkbox = QCheckBox("显示")
        self.show_key_checkbox.toggled.connect(self._toggle_api_key_visibility)
        api_row = QHBoxLayout()
        api_row.setContentsMargins(0, 0, 0, 0)
        api_row.addWidget(self.api_key_input, 1)
        api_row.addWidget(self.show_key_checkbox)
        form.addRow("API Key", api_row)

        self.base_url_input = QLineEdit(_clean_value(env_values.get("BASE_URL")) or DEFAULT_BASE_URL)
        self.base_url_input.setPlaceholderText(DEFAULT_BASE_URL)
        form.addRow("API Base URL", self.base_url_input)

        self.model_input = QLineEdit(_clean_value(env_values.get("MODEL_NAME")) or DEFAULT_MODEL_NAME)
        self.model_input.setPlaceholderText(DEFAULT_MODEL_NAME)
        form.addRow("Model Name", self.model_input)

        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setText("保存")
        cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        if cancel_button is not None:
            cancel_button.setText("取消")
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _toggle_api_key_visibility(self, checked: bool) -> None:
        mode = QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
        self.api_key_input.setEchoMode(mode)

    def _save(self) -> None:
        api_key = _clean_value(self.api_key_input.text())
        base_url = _clean_value(self.base_url_input.text()) or DEFAULT_BASE_URL
        model_name = _clean_value(self.model_input.text()) or DEFAULT_MODEL_NAME

        if not api_key or _is_placeholder_api_key(api_key, self.base_dir):
            QMessageBox.warning(self, "Invalid API Key", "请填写真实可用的 API Key。")
            self.api_key_input.setFocus()
            return

        current = _load_env_values(self.env_path)
        current["API_KEY"] = api_key
        current["BASE_URL"] = base_url
        current["MODEL_NAME"] = model_name

        lines = [f"API_KEY={current.pop('API_KEY')}", f"BASE_URL={current.pop('BASE_URL')}", f"MODEL_NAME={current.pop('MODEL_NAME')}"]
        for key, value in current.items():
            lines.append(f"{key}={value}")

        self.env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        load_dotenv(self.env_path, override=True)
        self.accept()


def needs_setup(base_dir: Path) -> bool:
    env_path = Path(base_dir) / ".env"
    values = _load_env_values(env_path)
    if not values:
        return True
    return _is_placeholder_api_key(values.get("API_KEY", ""), Path(base_dir))


def run_setup_wizard(base_dir: Path, app) -> bool:
    del app
    dialog = SetupWizard(Path(base_dir))
    return dialog_exec(dialog) == DIALOG_ACCEPTED
