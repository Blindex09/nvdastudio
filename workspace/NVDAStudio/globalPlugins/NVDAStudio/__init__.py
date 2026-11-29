"""NVDA GlobalPlugin for NVDA Studio using Claude or Codex in the background."""

from __future__ import annotations

import addonHandler
import core
import globalPluginHandler
import gui
from gui.settingsDialogs import NVDASettingsDialog
from scriptHandler import script
import wx

from . import config_store
from .dialogs import NVDAStudioDialog, NVDAStudioSettingsPanel

addonHandler.initTranslation()
config_store.init_config()


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	"""Opens the accessible NVDA Studio window connected to Claude Code or Codex."""

	# Translators: Name of the add-on's command category in Input gestures
	scriptCategory = _("NVDA Studio")

	# Translators: Description of the shortcut that opens NVDA Studio
	_DESC_OPEN_STUDIO = _("Opens NVDA Studio")

	def __init__(self, *args: object, **kwargs: object) -> None:
		super().__init__(*args, **kwargs)
		self._terminating = False
		self._dialog: NVDAStudioDialog | None = None
		self._menu_item: wx.MenuItem | None = None
		self._bind_owner: wx.EvtHandler | None = None
		if NVDAStudioSettingsPanel not in NVDASettingsDialog.categoryClasses:
			NVDASettingsDialog.categoryClasses.append(NVDAStudioSettingsPanel)
		self._ensure_menu_item()

	def _get_tools_menu(self) -> wx.Menu | None:
		main_frame = getattr(gui, "mainFrame", None)
		if not main_frame:
			return None
		menu = getattr(main_frame, "toolsMenu", None)
		if menu is not None:
			return menu
		sys_tray = getattr(main_frame, "sysTrayIcon", None)
		if sys_tray is not None:
			return getattr(sys_tray, "toolsMenu", None)
		return None

	def _get_bind_owner(self, tools_menu: wx.Menu) -> wx.EvtHandler | None:
		main_frame = getattr(gui, "mainFrame", None)
		if main_frame and getattr(main_frame, "toolsMenu", None) is tools_menu and hasattr(main_frame, "Bind"):
			return main_frame
		sys_tray = getattr(main_frame, "sysTrayIcon", None) if main_frame else None
		if sys_tray and getattr(sys_tray, "toolsMenu", None) is tools_menu and hasattr(sys_tray, "Bind"):
			return sys_tray
		if sys_tray and hasattr(sys_tray, "Bind"):
			return sys_tray
		if main_frame and hasattr(main_frame, "Bind"):
			return main_frame
		return None

	def _ensure_menu_item(self) -> None:
		if self._terminating:
			return
		tools_menu = self._get_tools_menu()
		if tools_menu is None:
			core.callLater(250, self._ensure_menu_item)
			return
		# Translators: Menu item label in NVDA Tools menu
		menu_label = _("&NVDA Studio\tNVDA+Alt+N")
		# Translators: Status help text for the NVDA Studio Tools menu item
		menu_help = _("Opens NVDA Studio to create and manage NVDA add-ons")
		self._menu_item = tools_menu.Append(wx.ID_ANY, menu_label, menu_help)
		self._bind_owner = self._get_bind_owner(tools_menu)
		if self._bind_owner is not None:
			self._bind_owner.Bind(wx.EVT_MENU, self._on_tools_menu, self._menu_item)

	def _on_tools_menu(self, event: wx.CommandEvent) -> None:
		wx.CallAfter(self._open_studio_dialog)

	@script(description=_DESC_OPEN_STUDIO, gesture="kb:NVDA+alt+n")
	def script_openStudio(self, gesture: object) -> None:
		"""Opens or focuses the accessible NVDA Studio window."""
		wx.CallAfter(self._open_studio_dialog)

	def _on_dialog_closed(self) -> None:
		self._dialog = None

	def _open_studio_dialog(self) -> None:
		if self._terminating:
			return
		if self._dialog is not None:
			try:
				self._dialog.Raise()
				self._dialog.SetFocus()
				return
			except (RuntimeError, AttributeError):
				self._dialog = None

		parent = getattr(gui, "mainFrame", None)
		if parent and hasattr(parent, "prePopup"):
			parent.prePopup()
		try:
			self._dialog = NVDAStudioDialog(parent, on_close=self._on_dialog_closed)
			self._dialog.Show()
			self._dialog.Raise()
		finally:
			if parent and hasattr(parent, "postPopup"):
				parent.postPopup()

	def terminate(self) -> None:
		"""Cleans up dialog, Tools menu item, and settings panel on unload."""
		self._terminating = True
		if self._dialog is not None:
			try:
				self._dialog.Close()
			except (RuntimeError, AttributeError):
				pass
			self._dialog = None
		if self._menu_item is not None:
			tools_menu = self._get_tools_menu()
			try:
				if tools_menu is not None and hasattr(tools_menu, "Remove"):
					tools_menu.Remove(self._menu_item)
			except (RuntimeError, AttributeError):
				pass
			if self._bind_owner is not None:
				try:
					self._bind_owner.Unbind(wx.EVT_MENU, source=None, id=self._menu_item.GetId())
				except (RuntimeError, AttributeError):
					pass
			self._menu_item = None
			self._bind_owner = None
		try:
			if NVDAStudioSettingsPanel in NVDASettingsDialog.categoryClasses:
				NVDASettingsDialog.categoryClasses.remove(NVDAStudioSettingsPanel)
		except (AttributeError, ValueError):
			pass
		super().terminate()
