# Copyright (c) 2026, POS Next and contributors
# For license information, please see license.txt

"""
Floor POS handoff: pull carts saved on the shop floor in Autyfy into the POS.

Autyfy exposes one endpoint (floor_pos_pull_api.php) with three actions:
list, pick and close. The bearer token must never reach the browser, so the
POS calls these whitelisted methods and the server talks to Autyfy.

Settings: the "Floor POS Settings" record (API URL, API Token, Timeout),
editable from the POS Settings screen (Fetch Cart tab) or the desk.
Anything left blank there falls back to site config, then the defaults:
    floor_pos_pull_token    bearer token (or the FLOOR_POS_PULL_TOKEN env var)
    floor_pos_pull_url      endpoint URL (default DEFAULT_URL)
    floor_pos_pull_timeout  seconds (default DEFAULT_TIMEOUT)
"""

import os

import frappe
import requests
from frappe import _
from frappe.utils import cint, cstr, flt

DEFAULT_URL = "https://iconcept.autyfy.com/floor_pos_pull_api.php"
DEFAULT_TIMEOUT = 20
SETTINGS_DOCTYPE = "Floor POS Settings"
CLOSE_REASONS = ("billed", "cancelled", "expired")

CUSTOMER_FIELDS = [
	"name", "customer_name", "mobile_no", "email_id", "custom_party_name_for_print",
	"customer_group", "custom_profession", "gstin", "gst_category", "customer_type",
	"customer_details", "custom_address_for_print",
]


# ── Autyfy client ────────────────────────────────────────────────────────────

def _saved_settings():
	"""Values from the Floor POS Settings record (empty if not migrated yet)."""
	if not frappe.db.exists("DocType", SETTINGS_DOCTYPE):
		return frappe._dict()
	doc = frappe.get_cached_doc(SETTINGS_DOCTYPE)
	return frappe._dict(
		url=cstr(doc.api_url).strip(),
		token=doc.get_password("api_token", raise_exception=False) if doc.api_token else None,
		timeout=cint(doc.timeout),
	)


def _settings():
	saved = _saved_settings()
	token = saved.token or frappe.conf.get("floor_pos_pull_token") or os.environ.get("FLOOR_POS_PULL_TOKEN")
	url = saved.url or frappe.conf.get("floor_pos_pull_url") or DEFAULT_URL
	timeout = saved.timeout or cint(frappe.conf.get("floor_pos_pull_timeout")) or DEFAULT_TIMEOUT
	return token, url, timeout


@frappe.whitelist()
def is_enabled():
	token, _url, _timeout = _settings()
	return bool(token)


SETTINGS_ROLE = "System Manager"


def _can_manage_settings():
	return SETTINGS_ROLE in frappe.get_roles()


@frappe.whitelist()
def get_floor_settings(pos_profile=None):
	"""Settings for the POS Settings screen, for System Managers only.

	Others get {"allowed": False} and the POS hides the tab. A token saved in
	the settings is never sent. A token that is still only in site config is
	sent once, prefilled, so the System Manager can save it into the settings.
	"""
	if not _can_manage_settings():
		return {"allowed": False}
	saved = _saved_settings()
	token, url, timeout = _settings()
	token_source = "settings" if saved.token else ("site_config" if token else None)
	return {
		"allowed": True,
		"api_url": url,
		"timeout": timeout,
		"token_set": bool(token),
		"token_source": token_source,
		"site_config_token": token if token_source == "site_config" else None,
	}


@frappe.whitelist(methods=["POST"])
def save_floor_settings(pos_profile=None, api_url=None, api_token=None, timeout=None):
	"""Save URL, token and timeout from the POS Settings screen (System Managers only).

	A blank token keeps the current one, except when the URL changes: then the
	token must be entered again, so the saved token is never sent to a new server.
	"""
	frappe.only_for(SETTINGS_ROLE)
	api_url = cstr(api_url).strip()
	api_token = cstr(api_token).strip()

	_token, current_url, _timeout = _settings()
	if api_url and api_url != current_url and not api_token:
		frappe.throw(_("Enter the API token again when changing the API URL."))

	doc = frappe.get_doc(SETTINGS_DOCTYPE)
	doc.api_url = api_url
	doc.timeout = cint(timeout) or DEFAULT_TIMEOUT
	if api_token:
		doc.api_token = api_token
	doc.flags.ignore_permissions = True
	doc.save()
	frappe.clear_document_cache(SETTINGS_DOCTYPE, SETTINGS_DOCTYPE)
	return get_floor_settings(pos_profile)


def _call_autyfy(payload):
	token, url, timeout = _settings()
	if not token:
		frappe.throw(_("Fetch Cart is not configured. Set the API token in POS Settings > Fetch Cart."))

	try:
		response = requests.post(
			url,
			json=payload,
			headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
			timeout=timeout,
		)
	except requests.Timeout:
		frappe.log_error(title="Floor POS: timeout", message=f"{payload.get('action')}: no reply in {timeout}s")
		frappe.throw(_("Autyfy did not reply within {0} seconds. Try again or raise the timeout in POS Settings.").format(timeout))
	except requests.RequestException as e:
		frappe.log_error(title="Floor POS: connection error", message=f"{payload.get('action')}: {e}")
		frappe.throw(_("Could not reach Autyfy. Check the internet connection and try again."))

	try:
		body = response.json()
	except ValueError:
		frappe.log_error(
			title="Floor POS: invalid response",
			message=f"{payload.get('action')}: HTTP {response.status_code}\n{response.text[:2000]}",
		)
		frappe.throw(_("Autyfy returned an unexpected response (HTTP {0}).").format(response.status_code))

	if response.status_code >= 400 or not body.get("success"):
		message = body.get("error") or body.get("message") or f"HTTP {response.status_code}"
		frappe.throw(_("Autyfy: {0}").format(message))

	return body.get("data") or {}


def _store_code(pos_profile):
	"""The Autyfy store code is the POS Profile name (CHD, MOH, ...)."""
	if not pos_profile or not frappe.db.exists("POS Profile", pos_profile):
		frappe.throw(_("Invalid POS Profile"))
	_check_profile_access(pos_profile)
	return pos_profile


def _check_profile_access(pos_profile):
	if "System Manager" in frappe.get_roles():
		return
	allowed = frappe.db.exists("POS Profile User", {"parent": pos_profile, "user": frappe.session.user})
	if not allowed and not frappe.has_permission("POS Profile", "read", pos_profile):
		frappe.throw(_("You are not allowed to use POS Profile {0}").format(pos_profile), frappe.PermissionError)


# ── Whitelisted API used by the POS ──────────────────────────────────────────

@frappe.whitelist()
def list_floor_carts(pos_profile):
	"""Open and in-progress floor carts for the store."""
	data = _call_autyfy({"action": "list", "pos_profile_code": _store_code(pos_profile)})
	carts = data.get("carts") or []
	return [_summarize_cart(c) for c in carts]


@frappe.whitelist()
def pick_floor_cart(pos_profile, handoff_token):
	"""Pick a cart (open -> wip) and resolve its customer and items for the POS."""
	if not handoff_token:
		frappe.throw(_("Cart token is required"))

	store = _store_code(pos_profile)
	data = _call_autyfy({"action": "pick", "pos_profile_code": store, "handoff_token": handoff_token})
	cart = data.get("cart") or data

	customer, customer_note = _resolve_customer(cart.get("customer") or {})
	items = [_resolve_item(row, pos_profile) for row in (cart.get("items") or [])]

	return {
		"cart": _summarize_cart(cart, handoff_token),
		"customer": customer,
		"customer_note": customer_note,
		"items": items,
	}


@frappe.whitelist()
def close_floor_cart(pos_profile, handoff_token, close_reason, invoice_number=None):
	if close_reason not in CLOSE_REASONS:
		frappe.throw(_("Invalid close reason"))
	payload = {
		"action": "close",
		"pos_profile_code": _store_code(pos_profile),
		"handoff_token": handoff_token,
		"close_reason": close_reason,
	}
	if invoice_number:
		payload["invoice_number"] = invoice_number
	return _call_autyfy(payload)


def close_billed_after_commit(pos_profile, handoff_token, invoice_number):
	"""Called by submit_invoice: close the cart as billed once the invoice is committed."""
	if not handoff_token:
		return

	def _close():
		try:
			close_floor_cart(pos_profile, handoff_token, "billed", invoice_number)
		except Exception:
			frappe.log_error(
				title="Floor POS: close after billing failed",
				message=f"Invoice {invoice_number}, store {pos_profile}\n{frappe.get_traceback()}",
				reference_doctype="Sales Invoice",
				reference_name=invoice_number,
			)

	frappe.db.after_commit.add(_close)


# ── Helpers ──────────────────────────────────────────────────────────────────

def _first(d, *keys):
	for key in keys:
		value = d.get(key)
		if value not in (None, ""):
			return value
	return None


def _summarize_cart(cart, handoff_token=None):
	customer = cart.get("customer") or {}
	items = cart.get("items") or []
	return {
		"handoff_token": handoff_token or cart.get("handoff_token"),
		"status": cart.get("status"),
		"created_ago": cart.get("created_ago"),
		"created_by": _first(cart, "created_by", "created_by_name", "salesperson"),
		"deadline_ago": _first(cart, "deadline_in", "expires_in", "deadline_ago"),
		"customer_name": _first(customer, "name", "customer_name"),
		"customer_phone": _first(customer, "phone", "mobile", "mobile_no"),
		"item_count": len(items),
		"total_qty": sum(flt(_first(i, "qty", "quantity") or 1) for i in items),
		"items_preview": ", ".join(
			cstr(_first(i, "product_name", "item_name", "name", "item_code", "sku")) for i in items[:3]
		),
	}


def _normalize_phone(phone):
	digits = "".join(ch for ch in cstr(phone) if ch.isdigit())
	return digits[-10:] if len(digits) >= 10 else digits


def _profession_value(value):
	if not value:
		return None
	options = frappe.db.get_value(
		"Custom Field", {"dt": "Customer", "fieldname": "custom_profession"}, "options"
	) or ""
	for option in options.split("\n"):
		if option.strip() and option.strip().lower() == cstr(value).strip().lower():
			return option.strip()
	return None


def _resolve_customer(block):
	"""Find the customer by phone (or GSTIN), else create one like the POS does.

	Returns (customer dict or None, note for the cashier or None).
	"""
	phone = _normalize_phone(_first(block, "phone", "mobile", "mobile_no"))
	name = cstr(_first(block, "name", "customer_name")).strip()
	email = cstr(_first(block, "email", "email_id")).strip()
	gstin = cstr(_first(block, "gst_number", "gstin")).strip().upper()
	profession = _profession_value(_first(block, "profession", "custom_profession"))

	existing = None
	if gstin and len(gstin) == 15:
		existing = frappe.db.get_value("Customer", {"gstin": gstin, "disabled": 0}, "name")
	if not existing and phone and len(phone) == 10:
		existing = frappe.db.get_value("Customer", {"name": phone, "disabled": 0}, "name") or \
			frappe.db.get_value("Customer", {"mobile_no": ["like", f"%{phone}"], "disabled": 0}, "name")

	address = _address_text(block)

	if existing:
		# Autyfy has the latest details: overwrite name, email, profession and address
		note = _sync_customer(existing, name, email, profession, address)
		return _customer_dict(existing), note

	if not phone or len(phone) != 10:
		return None, _("The floor cart has no valid phone number. Select or create the customer.")

	doc = frappe.get_doc({
		"doctype": "Customer",
		"customer_name": phone,
		"customer_type": "Individual",
		"customer_group": "Customers" if frappe.db.exists("Customer Group", "Customers") else "Individual",
		"territory": "All Territories",
		"mobile_no": f"+91-{phone}",
		"email_id": email,
		"custom_profession": profession or "",
		"custom_party_name_for_print": name,
		"custom_address_for_print": address or "",
		"gst_category": "Unregistered",
	})
	try:
		doc.insert()
	except Exception as e:
		frappe.log_error(title="Floor POS: customer create failed", message=frappe.get_traceback())
		frappe.clear_last_message()
		return None, _("Could not create customer {0}: {1}. Select or create the customer.").format(phone, cstr(e))

	note = None
	if gstin:
		note = _("Customer created as non-GST. Add GSTIN {0} by editing the customer if needed.").format(gstin)
	return _customer_dict(doc.name), note


def _address_text(block):
	"""One printable address from whatever address fields Autyfy sends (none yet)."""
	raw = block.get("address")
	if isinstance(raw, dict):
		block = {**block, **raw}
	parts = [
		_first(block, "address_line1", "address_line_1") or (raw if isinstance(raw, str) else None),
		_first(block, "address_line2", "address_line_2"),
		_first(block, "city"),
		_first(block, "state"),
		_first(block, "pincode", "pin_code", "zip"),
	]
	return ", ".join(cstr(p).strip() for p in parts if cstr(p).strip()) or None


def _sync_customer(customer, name, email, profession, address):
	"""Update the customer with Autyfy's values where they are given and different.

	Only name, email, profession and the non-GST print address are touched.
	A failure is logged and reported to the cashier; it never blocks the fetch.
	"""
	from frappe.utils import validate_email_address
	from pos_next.api.customers import update_customer

	current = frappe.db.get_value(
		"Customer", customer,
		["email_id", "custom_profession", "custom_party_name_for_print", "custom_address_for_print", "gstin"],
		as_dict=True,
	)
	updates = {}
	if name and name != cstr(current.custom_party_name_for_print).strip():
		updates["custom_party_name_for_print"] = name
	if profession and profession != current.custom_profession:
		updates["custom_profession"] = profession
	# GST customers keep their address in an Address record tied to the GSTIN; leave it alone
	if address and not current.gstin and address != cstr(current.custom_address_for_print).strip():
		updates["custom_address_for_print"] = address
	if email and email.lower() != cstr(current.email_id).strip().lower():
		if validate_email_address(email):
			updates["email_id"] = email

	if not updates:
		return None
	try:
		update_customer(customer, updates)
	except Exception as e:
		frappe.log_error(title="Floor POS: customer update failed", message=frappe.get_traceback(),
			reference_doctype="Customer", reference_name=customer)
		frappe.clear_last_message()
		return _("Could not update customer details from Autyfy: {0}").format(cstr(e))
	return None


def _customer_dict(name):
	return frappe.db.get_value("Customer", name, CUSTOMER_FIELDS, as_dict=True)


def _find_item_code(row):
	for key in ("item_code", "part_number", "sku", "barcode"):
		value = cstr(row.get(key)).strip()
		if not value:
			continue
		code = frappe.db.get_value("Item", {"name": value, "disabled": 0}, "name") \
			or frappe.db.get_value("Item Barcode", {"barcode": value}, "parent") \
			or frappe.db.get_value("Item", {"custom_alias": value, "disabled": 0}, "name")
		if code:
			return code
	return None


def _resolve_item(row, pos_profile):
	from pos_next.api.items import search_by_barcode

	qty = flt(_first(row, "qty", "quantity") or 1) or 1
	label = cstr(_first(row, "product_name", "item_name", "name") or "")
	source = {
		"product_name": label,
		"item_code": _first(row, "item_code"),
		"part_number": _first(row, "part_number"),
		"sku": _first(row, "sku"),
		"qty": qty,
		"rate": flt(_first(row, "rate", "price")),
	}

	item_code = _find_item_code(row)
	if not item_code:
		return {"source": source, "item": None,
				"error": _("Item not found in ERPNext ({0})").format(
					source["item_code"] or source["part_number"] or source["sku"] or label)}

	try:
		item = search_by_barcode(item_code, pos_profile)
	except Exception as e:
		frappe.clear_last_message()
		return {"source": source, "item": None, "error": cstr(e)}

	return {"source": source, "item": item, "error": None}
