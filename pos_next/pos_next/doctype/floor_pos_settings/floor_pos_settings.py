# Copyright (c) 2026, POS Next and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class FloorPOSSettings(Document):
	def validate(self):
		self.api_url = (self.api_url or "").strip()
		if self.api_url and not self.api_url.lower().startswith(("https://", "http://")):
			frappe.throw(_("API URL must start with https:// or http://"))
		if not self.timeout:
			self.timeout = 20
		if not (1 <= int(self.timeout) <= 120):
			frappe.throw(_("Timeout must be between 1 and 120 seconds"))
