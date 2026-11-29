"""Accessible dialog and NVDA settings panel for NVDAStudio."""

from __future__ import annotations

import threading
from typing import Callable

import addonHandler
import ui
import wx
from gui import guiHelper
from gui.message import MessageDialog, ReturnCode
from gui.settingsDialogs import SettingsPanel

from . import attachments, cli_manager, config_store, error_messages, question_parser
from .agent_runner import AgentRunner, TurnResult
from .attachments import AttachedAddon

addonHandler.initTranslation()

_PROVIDER_ORDER = (
	cli_manager.PROVIDER_CLAUDE,
	cli_manager.PROVIDER_CODEX,
	cli_manager.PROVIDER_OLLAMA,
)


class NVDAStudioDialog(wx.Dialog):
	"""Accessible NVDAStudio window for onboarding (install/login) and MCP interaction."""

	def __init__(self, parent: wx.Window | None, on_close: Callable[[], None] | None = None) -> None:
		# Translators: Title of the main NVDAStudio window
		title = _("NVDA Studio")
		super().__init__(parent, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
		self._on_close_cb = on_close
		self._runner = AgentRunner()
		self._status: cli_manager.ProviderStatus | None = None
		self._session_id: str | None = None
		self._attachments: list[AttachedAddon] = []
		self._active_question: str = ""
		self._selected_option: str = ""
		self._question_buttons: list[wx.ToggleButton] = []
		self._busy = False
		self._closing = False

		main_sizer = wx.BoxSizer(wx.VERTICAL)

		provider_row = wx.BoxSizer(wx.HORIZONTAL)
		# Translators: Label for the AI provider selector
		provider_lbl = wx.StaticText(self, label=_("Provider:"))
		provider_row.Add(provider_lbl, flag=wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, border=8)

		# Translators: Choice label for Claude Code CLI
		choice_claude = _("Claude (Claude subscription)")
		# Translators: Choice label for OpenAI Codex CLI
		choice_codex = _("Codex (ChatGPT subscription)")
		# Translators: Choice label for Ollama Cloud CLI
		choice_ollama = _("Ollama Cloud (Ollama account)")
		self._provider_choice = wx.Choice(self, choices=[choice_claude, choice_codex, choice_ollama])
		# Translators: Accessible name for the provider selector
		self._provider_choice.SetName(_("Select AI provider (Claude, Codex, or Ollama Cloud)"))
		initial_provider = config_store.get_provider()
		initial_idx = _PROVIDER_ORDER.index(initial_provider) if initial_provider in _PROVIDER_ORDER else 0
		self._provider_choice.SetSelection(initial_idx)
		self._provider_choice.Bind(wx.EVT_CHOICE, self._on_provider_changed)
		provider_row.Add(self._provider_choice, proportion=1, flag=wx.RIGHT, border=8)

		# Translators: Button to re-check CLI installation and login status
		refresh_label = _("&Refresh status")
		self._refresh_btn = wx.Button(self, wx.ID_ANY, label=refresh_label)
		# Translators: Accessible name for the refresh status button
		self._refresh_btn.SetName(_("Refresh installation and sign-in status"))
		self._refresh_btn.Bind(wx.EVT_BUTTON, lambda _e: self._probe_async())
		provider_row.Add(self._refresh_btn)
		main_sizer.Add(provider_row, flag=wx.ALL | wx.EXPAND, border=10)

		# Translators: Initial status shown while checking the selected CLI
		self._status_label = wx.StaticText(self, label=_("Checking selected provider..."))
		main_sizer.Add(self._status_label, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, border=10)

		onboarding_row = wx.BoxSizer(wx.HORIZONTAL)
		# Translators: Button to install the selected CLI automatically
		self._install_btn = wx.Button(self, wx.ID_ANY, label=_("&Install now"))
		# Translators: Accessible name for the install CLI button
		self._install_btn.SetName(_("Install selected provider and add to PATH"))
		self._install_btn.Bind(wx.EVT_BUTTON, self._on_install)
		onboarding_row.Add(self._install_btn, flag=wx.RIGHT, border=8)

		# Translators: Button to sign in to the selected CLI in the browser
		self._login_btn = wx.Button(self, wx.ID_ANY, label=_("&Connect account"))
		# Translators: Accessible name for the sign in button
		self._login_btn.SetName(_("Connect selected provider account in browser"))
		self._login_btn.Bind(wx.EVT_BUTTON, self._on_login)
		onboarding_row.Add(self._login_btn)
		main_sizer.Add(onboarding_row, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM, border=10)

		# Translators: Label for the conversation history area
		history_lbl = wx.StaticText(self, label=_("Session history:"))
		main_sizer.Add(history_lbl, flag=wx.LEFT | wx.RIGHT, border=10)
		self._history_ctrl = wx.TextCtrl(
			self,
			style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2,
			size=(640, 240),
		)
		# Translators: Accessible name for the session history text box
		self._history_ctrl.SetName(_("NVDA Studio session history"))
		main_sizer.Add(self._history_ctrl, proportion=1, flag=wx.ALL | wx.EXPAND, border=10)

		self._question_title = wx.StaticText(self, label="")
		main_sizer.Add(self._question_title, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, border=10)

		self._question_buttons_panel = wx.Panel(self)
		self._question_buttons_sizer = wx.BoxSizer(wx.VERTICAL)
		self._question_buttons_panel.SetSizer(self._question_buttons_sizer)
		main_sizer.Add(self._question_buttons_panel, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, border=10)
		self._question_title.Show(False)
		self._question_buttons_panel.Show(False)

		# Translators: Label for the user prompt input box
		prompt_lbl = wx.StaticText(self, label=_("Your request (Enter sends, Shift+Enter new line):"))
		main_sizer.Add(prompt_lbl, flag=wx.LEFT | wx.RIGHT, border=10)
		self._prompt_ctrl = wx.TextCtrl(
			self,
			style=wx.TE_MULTILINE | wx.TE_PROCESS_ENTER,
			size=(640, 90),
		)
		# Translators: Accessible name for the user prompt text box
		self._prompt_ctrl.SetName(_("Type your request. Press Enter to send or Shift+Enter for a new line"))
		self._prompt_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_prompt_key_down)
		main_sizer.Add(self._prompt_ctrl, flag=wx.ALL | wx.EXPAND, border=10)

		attach_status_row = wx.BoxSizer(wx.HORIZONTAL)
		self._attachments_label = wx.StaticText(self, label="")
		attach_status_row.Add(self._attachments_label, proportion=1, flag=wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, border=8)
		# Translators: Button to clear attached add-ons
		clear_attach_label = _("&Clear attachments")
		self._clear_attachments_btn = wx.Button(self, wx.ID_ANY, label=clear_attach_label)
		# Translators: Accessible name for clear attachments button
		self._clear_attachments_btn.SetName(_("Remove attached add-ons"))
		self._clear_attachments_btn.Bind(wx.EVT_BUTTON, self._on_clear_attachments)
		attach_status_row.Add(self._clear_attachments_btn)
		main_sizer.Add(attach_status_row, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, border=10)

		actions_row = wx.BoxSizer(wx.HORIZONTAL)
		# Translators: Button to attach an existing add-on package or folder for inspection
		self._attach_btn = wx.Button(self, wx.ID_ANY, label=_("&Attach"))
		# Translators: Accessible name for the attach add-on button
		self._attach_btn.SetName(_("Attach add-on (.nvda-addon or folder) to inspect"))
		self._attach_btn.Bind(wx.EVT_BUTTON, self._on_attach)
		actions_row.Add(self._attach_btn, flag=wx.RIGHT, border=8)

		# Translators: Primary button to send the prompt to the background agent
		self._send_btn = wx.Button(self, wx.ID_ANY, label=_("&Send"))
		# Translators: Accessible name for the send prompt button
		self._send_btn.SetName(_("Send request to background agent"))
		self._send_btn.SetDefault()
		self._send_btn.Bind(wx.EVT_BUTTON, self._on_send)
		actions_row.Add(self._send_btn, flag=wx.RIGHT, border=8)

		# Translators: Button to cancel the running background operation
		self._cancel_btn = wx.Button(self, wx.ID_ANY, label=_("&Cancel"))
		# Translators: Accessible name for the cancel button
		self._cancel_btn.SetName(_("Cancel operation in progress"))
		self._cancel_btn.Bind(wx.EVT_BUTTON, self._on_cancel)
		actions_row.Add(self._cancel_btn, flag=wx.RIGHT, border=8)

		# Translators: Button to start a fresh conversation session
		self._new_session_btn = wx.Button(self, wx.ID_ANY, label=_("&New session"))
		# Translators: Accessible name for the new session button
		self._new_session_btn.SetName(_("Start a new conversation session"))
		self._new_session_btn.Bind(wx.EVT_BUTTON, self._on_new_session)
		actions_row.Add(self._new_session_btn, flag=wx.RIGHT, border=8)

		# Translators: Close button for the NVDAStudio window
		close_btn = wx.Button(self, wx.ID_CLOSE, label=_("&Close"))
		# Translators: Accessible name for the close button
		close_btn.SetName(_("Close NVDA Studio window"))
		close_btn.Bind(wx.EVT_BUTTON, lambda _e: self.Close())
		actions_row.Add(close_btn)

		main_sizer.Add(actions_row, flag=wx.ALL | wx.ALIGN_RIGHT, border=10)

		self.Bind(wx.EVT_CLOSE, self._on_close_window)
		self.SetEscapeId(wx.ID_CLOSE)
		self.SetSizerAndFit(main_sizer)
		self.CentreOnScreen()

		self._set_controls_state(installed=False, logged_in=False, busy=True)
		self._probe_async()

	def _selected_provider(self) -> str:
		idx = self._provider_choice.GetSelection()
		if 0 <= idx < len(_PROVIDER_ORDER):
			return _PROVIDER_ORDER[idx]
		return cli_manager.PROVIDER_CLAUDE

	def _provider_display_name(self, provider: str) -> str:
		if provider == cli_manager.PROVIDER_CLAUDE:
			return "Claude"
		if provider == cli_manager.PROVIDER_OLLAMA:
			return "Ollama Cloud"
		return "Codex"

	def _install_confirmation_message(self, provider: str, name: str) -> str:
		if provider == cli_manager.PROVIDER_CLAUDE:
			# Translators: Confirmation message before running the official Claude Code installer
			return _(
				"This will download and run the official {name} installer (https://claude.ai/install.ps1) "
				"and add its folder to your Windows User PATH.\n\nDo you want to continue?"
			).format(name=name)
		if provider == cli_manager.PROVIDER_OLLAMA:
			# Translators: Confirmation message before running the official Ollama Cloud installer
			return _(
				"This will download and run the official {name} installer (https://ollama.com/install.ps1), "
				"install an auxiliary agent CLI (Claude Code) if needed, and update your Windows User PATH.\n\n"
				"Do you want to continue?"
			).format(name=name)
		# Translators: Confirmation message before running the official Codex CLI installer
		return _(
			"This will install the official {name} CLI (@openai/codex via npm, or https://chatgpt.com/codex/install.ps1) "
			"and add its folder to your Windows User PATH.\n\nDo you want to continue?"
		).format(name=name)

	def _set_controls_state(self, *, installed: bool, logged_in: bool, busy: bool) -> None:
		self._busy = busy
		ready = installed and logged_in
		has_attachments = bool(self._attachments)
		has_options = bool(self._question_buttons)
		self._provider_choice.Enable(not busy)
		self._refresh_btn.Enable(not busy)
		self._install_btn.Show(not installed)
		self._install_btn.Enable((not installed) and (not busy))
		self._login_btn.Show(installed and not logged_in)
		self._login_btn.Enable(installed and (not logged_in) and (not busy))
		self._question_title.Show(has_options)
		self._question_buttons_panel.Show(has_options)
		for btn in self._question_buttons:
			btn.Enable(ready and not busy)
		self._attachments_label.Show(has_attachments)
		self._clear_attachments_btn.Show(has_attachments)
		self._clear_attachments_btn.Enable(has_attachments and ready and not busy)
		self._prompt_ctrl.Enable(ready and not busy)
		self._attach_btn.Enable(ready and not busy)
		self._send_btn.Enable(ready and not busy)
		self._cancel_btn.Enable(busy)
		self._new_session_btn.Enable(ready and not busy)
		self.Layout()

	def _clear_question_options(self) -> None:
		self._active_question = ""
		self._selected_option = ""
		for btn in self._question_buttons:
			btn.Destroy()
		self._question_buttons.clear()
		self._question_buttons_sizer.Clear()
		self._question_title.SetLabel("")
		self._question_title.Show(False)
		self._question_buttons_panel.Show(False)
		self._question_buttons_panel.Layout()
		self.Layout()

	def _show_question_options(self, question: str, options: tuple[str, ...]) -> None:
		self._clear_question_options()
		if not options:
			return
		self._active_question = question
		if question:
			# Translators: Heading shown above selectable buttons when NVDAStudio asks a question
			header = _("Question: {question}").format(question=question)
		else:
			# Translators: Fallback heading shown above selectable option buttons
			header = _("Choose an option:")
		self._question_title.SetLabel(header)
		for idx, opt in enumerate(options, start=1):
			btn = wx.ToggleButton(self._question_buttons_panel, wx.ID_ANY, label=opt)
			# Translators: Accessible name for a selectable option button in an NVDAStudio question
			btn.SetName(_("Option {index}: {option}").format(index=idx, option=opt))
			btn.Bind(wx.EVT_TOGGLEBUTTON, lambda _evt, option=opt, button=btn: self._on_option_toggled(option, button))
			self._question_buttons_sizer.Add(btn, flag=wx.BOTTOM | wx.EXPAND, border=4)
			self._question_buttons.append(btn)
		self._question_title.Show(True)
		self._question_buttons_panel.Show(True)
		self._question_buttons_panel.Layout()
		self.Layout()
		current_size = self.GetSize()
		best_size = self.GetBestSize()
		if best_size.height > current_size.height:
			self.SetSize((max(current_size.width, best_size.width), min(best_size.height, 760)))

	def _on_option_toggled(self, option: str, clicked: wx.ToggleButton) -> None:
		if clicked.GetValue():
			for btn in self._question_buttons:
				if btn is not clicked and btn.GetValue():
					btn.SetValue(False)
			self._selected_option = option
			# Translators: Spoken and displayed when the user selects a question option button
			msg = _("Selected option: {option}. Press Send to confirm or type additional details.").format(
				option=option,
			)
			self._status_label.SetLabel(msg)
			ui.message(msg)
		else:
			self._selected_option = ""
			# Translators: Spoken and displayed when the user unchecks the selected option button
			msg = _("Selection cleared.")
			self._status_label.SetLabel(msg)
			ui.message(msg)

	def _on_prompt_key_down(self, event: wx.KeyEvent) -> None:
		key = event.GetKeyCode()
		if key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
			if event.ShiftDown():
				self._prompt_ctrl.WriteText("\n")
				return
			if not event.ControlDown() and not event.AltDown():
				self._on_send(event)
				return
		event.Skip()

	def _on_provider_changed(self, event: wx.CommandEvent) -> None:
		provider = self._selected_provider()
		config_store.set_provider(provider)
		self._session_id = None
		self._clear_question_options()
		self._probe_async()

	def _probe_async(self) -> None:
		provider = self._selected_provider()
		name = self._provider_display_name(provider)
		ollama_signed_in = config_store.is_ollama_signed_in()
		# Translators: Status message while probing CLI installation and login
		self._status_label.SetLabel(_("Checking whether {name} is installed and signed in...").format(name=name))
		self._set_controls_state(installed=False, logged_in=False, busy=True)

		def _worker() -> None:
			status = cli_manager.probe_provider(provider, ollama_signed_in=ollama_signed_in)
			if not self._closing:
				wx.CallAfter(self._apply_status, status)

		threading.Thread(target=_worker, daemon=True).start()

	def _apply_status(self, status: cli_manager.ProviderStatus) -> None:
		if self._closing:
			return
		self._status = status
		if status.provider == cli_manager.PROVIDER_OLLAMA and status.installed:
			config_store.set_ollama_signed_in(status.logged_in)
		name = self._provider_display_name(status.provider)
		if not status.installed:
			# Translators: Status shown when the selected CLI is not installed on the computer
			text = _("{name} is not installed. Press Install now to download and add it to PATH.").format(name=name)
			self._status_label.SetLabel(text)
			self._set_controls_state(installed=False, logged_in=False, busy=False)
			self._install_btn.SetFocus()
			ui.message(text)
			return

		if not status.logged_in:
			# Translators: Status shown when the selected CLI is installed but not signed in
			text = _("{name} found, but you are not signed in yet. Press Connect account to sign in.").format(name=name)
			self._status_label.SetLabel(text)
			self._set_controls_state(installed=True, logged_in=False, busy=False)
			self._login_btn.SetFocus()
			ui.message(text)
			return

		account = f" ({status.account_info})" if status.account_info else ""
		# Translators: Status shown when the selected CLI is ready for background interaction
		text = _("{name} connected{account}. NVDA Studio ready.").format(
			name=name,
			account=account,
		)
		self._status_label.SetLabel(text)
		self._set_controls_state(installed=True, logged_in=True, busy=False)
		self._prompt_ctrl.SetFocus()
		ui.message(text)

	def _on_install(self, event: wx.CommandEvent) -> None:
		provider = self._selected_provider()
		name = self._provider_display_name(provider)
		# Translators: Title of the confirmation dialog before installing an external CLI
		confirm_title = _("Confirm {name} installation").format(name=name)
		confirm_msg = self._install_confirmation_message(provider, name)
		if MessageDialog.confirm(confirm_msg, confirm_title, parent=self) != ReturnCode.OK:
			# Translators: Spoken and displayed when the user cancels CLI installation
			cancel_msg = _("Installation cancelled.")
			self._status_label.SetLabel(cancel_msg)
			ui.message(cancel_msg)
			self._install_btn.SetFocus()
			return
		# Translators: Status and speech message while installing the CLI
		msg = _("Installing {name} and adding it to PATH. Please wait...").format(name=name)
		self._status_label.SetLabel(msg)
		self._set_controls_state(installed=False, logged_in=False, busy=True)
		ui.message(msg)

		def _worker() -> None:
			res = cli_manager.install_cli(provider)
			if not self._closing:
				wx.CallAfter(self._after_install, provider, res)

		threading.Thread(target=_worker, daemon=True).start()

	def _after_install(self, provider: str, result: cli_manager.ActionResult) -> None:
		if self._closing:
			return
		name = self._provider_display_name(provider)
		if result.ok:
			# Translators: Spoken when CLI installation completes successfully
			ui.message(_("{name} installed and configured in PATH.").format(name=name))
			self._probe_async()
			return
		spoken = error_messages.format_error(result.message, provider=provider, context="install", translate=_)
		self._status_label.SetLabel(spoken)
		self._set_controls_state(installed=False, logged_in=False, busy=False)
		self._install_btn.SetFocus()
		ui.message(spoken)

	def _on_login(self, event: wx.CommandEvent) -> None:
		provider = self._selected_provider()
		name = self._provider_display_name(provider)
		binary = self._status.binary_path if self._status else ""
		# Translators: Status and speech message while signing in via browser
		msg = _("Opening {name} sign-in in your browser. Complete login to unlock the session...").format(name=name)
		self._status_label.SetLabel(msg)
		self._set_controls_state(installed=True, logged_in=False, busy=True)
		ui.message(msg)

		def _worker() -> None:
			res = cli_manager.login_cli(provider, binary)
			if not self._closing:
				wx.CallAfter(self._after_login, provider, res)

		threading.Thread(target=_worker, daemon=True).start()

	def _after_login(self, provider: str, result: cli_manager.ActionResult) -> None:
		if self._closing:
			return
		if result.ok:
			if provider == cli_manager.PROVIDER_OLLAMA:
				config_store.set_ollama_signed_in(True)
			name = self._provider_display_name(provider)
			# Translators: Spoken when CLI browser sign-in completes successfully
			ui.message(_("{name} account connected successfully.").format(name=name))
			self._probe_async()
			return
		spoken = error_messages.format_error(result.message, provider=provider, context="login", translate=_)
		self._status_label.SetLabel(spoken)
		self._set_controls_state(installed=True, logged_in=False, busy=False)
		self._login_btn.SetFocus()
		ui.message(spoken)

	def _append_history(self, speaker: str, text: str) -> None:
		existing = self._history_ctrl.GetValue()
		block = f"{speaker}:\n{text.strip()}\n\n"
		self._history_ctrl.SetValue(existing + block)
		self._history_ctrl.ShowPosition(len(self._history_ctrl.GetValue()))

	def _refresh_attachments_label(self) -> None:
		if not self._attachments:
			self._attachments_label.SetLabel("")
		else:
			names = ", ".join(item.display_name for item in self._attachments)
			# Translators: Label listing currently attached add-ons ready to send
			self._attachments_label.SetLabel(_("Attached: {names}").format(names=names))
		installed = bool(self._status and self._status.installed)
		logged_in = bool(self._status and self._status.logged_in)
		self._set_controls_state(installed=installed, logged_in=logged_in, busy=self._busy)

	def _on_attach(self, event: wx.CommandEvent) -> None:
		if self._busy or not self._status or not (self._status.installed and self._status.logged_in):
			return
		# Translators: File dialog title for attaching an NVDA add-on
		dlg_title = _("Select NVDA add-on (.nvda-addon or manifest.ini)")
		# Translators: File filter in the attach add-on file dialog
		wildcard = _("NVDA add-ons (*.nvda-addon;manifest.ini)|*.nvda-addon;manifest.ini|All files (*.*)|*.*")
		with wx.FileDialog(
			self,
			message=dlg_title,
			wildcard=wildcard,
			style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
		) as file_dlg:
			if file_dlg.ShowModal() != wx.ID_OK:
				self._prompt_ctrl.SetFocus()
				return
			selected_path = file_dlg.GetPath()

		workspace = config_store.get_workspace_path()
		# Translators: Spoken while copying the attached add-on into the workspace
		busy_msg = _("Staging attachment in workspace...")
		self._status_label.SetLabel(busy_msg)
		self._set_controls_state(installed=True, logged_in=True, busy=True)
		ui.message(busy_msg)

		def _worker() -> None:
			try:
				attached: AttachedAddon | None = attachments.stage_attachment(selected_path, workspace)
				err = ""
			except (ValueError, OSError) as exc:
				attached = None
				err = str(exc)
			if not self._closing:
				wx.CallAfter(self._after_attach, attached, err)

		threading.Thread(target=_worker, daemon=True).start()

	def _after_attach(self, attached: AttachedAddon | None, error: str) -> None:
		if self._closing:
			return
		self._busy = False
		if attached is not None:
			self._attachments = [item for item in self._attachments if item.workspace_ref != attached.workspace_ref]
			self._attachments.append(attached)
			# Translators: Spoken and displayed when an add-on attachment is ready
			msg = _("Add-on attached: {name}. Type your request and press Enter to send.").format(
				name=attached.display_name,
			)
			self._status_label.SetLabel(msg)
			self._refresh_attachments_label()
			ui.message(msg)
		else:
			spoken = error_messages.format_error(error, context="attach", translate=_)
			self._status_label.SetLabel(spoken)
			self._refresh_attachments_label()
			ui.message(spoken)
		self._prompt_ctrl.SetFocus()

	def _on_clear_attachments(self, event: wx.CommandEvent) -> None:
		self._attachments.clear()
		self._refresh_attachments_label()
		# Translators: Spoken when attached add-ons are cleared
		msg = _("Attachments cleared.")
		self._status_label.SetLabel(msg)
		ui.message(msg)
		self._prompt_ctrl.SetFocus()

	def _on_send(self, event: wx.Event) -> None:
		if self._busy or not self._status or not (self._status.installed and self._status.logged_in):
			return
		raw_prompt = self._prompt_ctrl.GetValue().strip()
		selected_option = self._selected_option
		active_question = self._active_question
		if not raw_prompt and not self._attachments and not selected_option:
			# Translators: Spoken when user presses Send with an empty prompt, no option selected, and no attachments
			ui.message(_("Type a request, choose an option, or attach an add-on before sending."))
			self._prompt_ctrl.SetFocus()
			return
		if not raw_prompt and not selected_option:
			# Translators: Default prompt sent when the user attached an add-on without typing text
			raw_prompt = _("Examine the attached add-on.")

		is_question_answer = bool(selected_option)
		if selected_option and raw_prompt:
			user_answer = f"{selected_option}\n\nComplemento: {raw_prompt}"
		elif selected_option:
			user_answer = selected_option
		else:
			user_answer = raw_prompt

		if selected_option and active_question:
			prompt_body = f"Resposta à pergunta ({active_question}): {user_answer}"
		else:
			prompt_body = user_answer

		pending_attachments = list(self._attachments)
		attach_block = attachments.format_attachments_prompt(pending_attachments)
		full_prompt = f"{attach_block}\n\nPedido do usuário:\n{prompt_body}" if attach_block else prompt_body
		if pending_attachments:
			# Translators: Prefix in session history showing attached add-on names
			history_text = _("[Attachments: {names}]\n{text}").format(
				names=", ".join(a.display_name for a in pending_attachments),
				text=user_answer,
			)
		else:
			history_text = user_answer

		provider = self._status.provider
		binary = self._status.binary_path
		python_exe, mcp_src, workspace = config_store.resolve_mcp_settings()
		enable_subagent_review = config_store.is_subagent_review_enabled()
		session_id = self._session_id

		# Translators: Label for user messages in session history
		self._append_history(_("You"), history_text)
		self._prompt_ctrl.SetValue("")
		self._attachments.clear()
		self._refresh_attachments_label()
		self._clear_question_options()
		# Translators: Status while NVDAStudio executes a request in the background
		busy_msg = _("NVDAStudio is processing your request in the background...")
		self._status_label.SetLabel(busy_msg)
		self._set_controls_state(installed=True, logged_in=True, busy=True)
		ui.message(busy_msg)

		def _worker() -> None:
			res = self._runner.run_turn(
				provider,
				binary,
				full_prompt,
				session_id=session_id,
				python_exe=python_exe,
				mcp_src=mcp_src,
				workspace=workspace,
				enable_subagent_review=enable_subagent_review,
				has_attachments=bool(pending_attachments),
				route_prompt=user_answer,
				is_question_answer=is_question_answer,
			)
			if not self._closing:
				wx.CallAfter(self._after_turn, provider, res)

		threading.Thread(target=_worker, daemon=True).start()

	def _after_turn(self, provider: str, result: TurnResult) -> None:
		if self._closing:
			return
		if result.session_id:
			self._session_id = result.session_id
		if result.ok:
			parsed = question_parser.parse_reply_question(result.reply)
			# Translators: Label for NVDAStudio responses in session history
			self._append_history(_("NVDAStudio"), parsed.clean_reply)
			if parsed.options:
				self._show_question_options(parsed.question, parsed.options)
				# Translators: Status when NVDAStudio asks an interactive question with option buttons
				self._status_label.SetLabel(_("NVDAStudio asked a question. Choose an option and press Send."))
				self._set_controls_state(installed=True, logged_in=True, busy=False)
				self._question_buttons[0].SetFocus()
				# Translators: Spoken cue telling the user that selectable option buttons are available
				cue = _("Choose one of the available options and press Send.")
				wx.CallAfter(ui.message, f"{parsed.clean_reply}\n{cue}")
			else:
				self._clear_question_options()
				# Translators: Status after a successful turn
				self._status_label.SetLabel(_("NVDAStudio replied. Session ready."))
				self._set_controls_state(installed=True, logged_in=True, busy=False)
				self._prompt_ctrl.SetFocus()
				wx.CallAfter(ui.message, parsed.clean_reply)
		else:
			spoken = error_messages.format_error(result.error, provider=provider, context="turn", translate=_)
			history_text = error_messages.format_history_error(spoken, result.error, translate=_)
			# Translators: Prefix for errors shown in session history
			self._append_history(_("Error"), history_text)
			self._status_label.SetLabel(spoken)
			if provider == cli_manager.PROVIDER_OLLAMA and error_messages.is_auth_error(result.error):
				config_store.set_ollama_signed_in(False)
				self._set_controls_state(installed=True, logged_in=False, busy=False)
				self._login_btn.SetFocus()
			else:
				self._set_controls_state(installed=True, logged_in=True, busy=False)
				self._prompt_ctrl.SetFocus()
			ui.message(spoken)

	def _on_cancel(self, event: wx.CommandEvent) -> None:
		self._runner.cancel()
		# Translators: Spoken when the user requests cancelling the current operation
		ui.message(_("Cancelling operation in progress..."))

	def _on_new_session(self, event: wx.CommandEvent) -> None:
		self._session_id = None
		self._history_ctrl.SetValue("")
		self._clear_question_options()
		# Translators: Spoken when starting a fresh session
		msg = _("New session started.")
		self._status_label.SetLabel(msg)
		ui.message(msg)
		self._prompt_ctrl.SetFocus()

	def _on_close_window(self, event: wx.CloseEvent) -> None:
		self._closing = True
		self._runner.cancel()
		if self._on_close_cb is not None:
			self._on_close_cb()
		self.Destroy()


class NVDAStudioSettingsPanel(SettingsPanel):
	"""Settings panel registered in NVDA Preferences > Settings."""

	# Translators: Title of the NVDAStudio category in NVDA Settings
	title = _("NVDA Studio")

	def makeSettings(self, settingsSizer: wx.Sizer) -> None:
		"""Builds accessible settings controls for provider and MCP paths."""
		helper = guiHelper.BoxSizerHelper(self, sizer=settingsSizer)

		# Translators: Label for default provider setting
		provider_label = _("Default provider:")
		# Translators: Choice label for Claude
		choice_claude = _("Claude (Claude subscription)")
		# Translators: Choice label for Codex
		choice_codex = _("Codex (ChatGPT subscription)")
		# Translators: Choice label for Ollama Cloud
		choice_ollama = _("Ollama Cloud (Ollama account)")
		self._provider_choice = helper.addLabeledControl(
			provider_label,
			wx.Choice,
			choices=[choice_claude, choice_codex, choice_ollama],
		)
		# Translators: Accessible name for default provider choice in settings
		self._provider_choice.SetName(_("Default NVDA Studio provider"))
		saved_provider = config_store.get_provider()
		saved_idx = _PROVIDER_ORDER.index(saved_provider) if saved_provider in _PROVIDER_ORDER else 0
		self._provider_choice.SetSelection(saved_idx)

		# Translators: Label for custom Python executable path
		python_label = _("Python executable (empty = automatic):")
		self._python_ctrl = helper.addLabeledControl(
			python_label,
			wx.TextCtrl,
			value=config_store.get_python_executable(),
		)
		# Translators: Accessible name for Python executable path input
		self._python_ctrl.SetName(_("Path to Python executable for running the MCP server"))

		# Translators: Label for NVDAStudio src path
		src_label = _("NVDAStudio src folder (empty = automatic):")
		self._src_ctrl = helper.addLabeledControl(
			src_label,
			wx.TextCtrl,
			value=config_store.get_mcp_src_path(),
		)
		# Translators: Accessible name for NVDAStudio src path input
		self._src_ctrl.SetName(_("Path to the NVDAStudio MCP src folder"))

		# Translators: Label for NVDAStudio workspace folder
		ws_label = _("Add-ons workspace folder (empty = automatic):")
		self._ws_ctrl = helper.addLabeledControl(
			ws_label,
			wx.TextCtrl,
			value=config_store.get_workspace_path(),
		)
		# Translators: Accessible name for NVDAStudio workspace input
		self._ws_ctrl.SetName(_("Path to the workspace folder where add-ons are created"))

		# Translators: Checkbox to enable optional subagent code and accessibility review for large add-ons
		subagent_label = _("&Enable subagent review for large add-ons")
		self._subagent_checkbox = wx.CheckBox(self, label=subagent_label)
		# Translators: Accessible name for the subagent review checkbox
		self._subagent_checkbox.SetName(_("Enable subagent review for large add-ons"))
		self._subagent_checkbox.SetValue(config_store.is_subagent_review_enabled())
		helper.addItem(self._subagent_checkbox)

	def onSave(self) -> None:
		"""Persists settings when the user saves NVDA Settings."""
		idx = self._provider_choice.GetSelection()
		chosen = _PROVIDER_ORDER[idx] if 0 <= idx < len(_PROVIDER_ORDER) else cli_manager.PROVIDER_CLAUDE
		config_store.set_provider(chosen)
		config_store.set_python_executable(self._python_ctrl.GetValue())
		config_store.set_mcp_src_path(self._src_ctrl.GetValue())
		config_store.set_workspace_path(self._ws_ctrl.GetValue())
		config_store.set_subagent_review_enabled(bool(self._subagent_checkbox.GetValue()))
