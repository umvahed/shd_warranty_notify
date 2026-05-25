import logging
from odoo import models, fields, api

_logger = logging.getLogger(__name__)

# ── Confirmed field names from web_save payload ──────────────────────────────
F_SP            = 'x_studio_service_providers_1'          # Many2one → res.partner (Service Provider)
F_SP_CONTACT    = 'x_studio_sp_contact'                   # Char – SP phone
F_SP_MOBILE     = 'x_studio_sp_mobile'                    # Char – SP mobile
F_CUSTOMER      = 'x_studio_many2one_field_dvzfe'         # Many2one → res.partner (Customer)
F_CUST_TEL      = 'x_studio_contact_number'               # Char – customer contact number
F_EMAIL2SMS     = 'x_studio_email'                        # Char – WinSMS email-to-SMS addresses
F_WARR_EMAIL    = 'x_studio_warranty_email'               # Char – customer real email
F_WARR_YEAR     = 'x_studio_warranty_year'                # Char/Selection


# ── SMS helpers ──────────────────────────────────────────────────────────────

def _clean_number(num: str) -> str:
    """Normalise a SA phone number to 27XXXXXXXXX."""
    n = num.strip().replace(' ', '').replace('-', '').replace('(', '').replace(')', '')
    if n.startswith('+'):
        n = n[1:]
    if n.startswith('0') and len(n) > 1:
        n = '27' + n[1:]
    return n


def _is_mobile(cleaned: str) -> bool:
    """True if the normalised number is a SA mobile (not a landline)."""
    if cleaned.startswith('27') and len(cleaned) > 2:
        return cleaned[2] not in ('1', '2')
    return True


def _build_winsms(*raw_numbers) -> str:
    """Return comma-separated WinSMS addresses from any number of raw inputs."""
    entries, seen = [], set()
    for raw in raw_numbers:
        if not raw or not raw.strip():
            continue
        cleaned = _clean_number(raw)
        if cleaned and _is_mobile(cleaned) and cleaned not in seen:
            entries.append(cleaned + '@winsms.net')
            seen.add(cleaned)
    return ','.join(entries)


# ── Stage → (customer_email_xmlid, sms_xmlid, sp_xmlid) ─────────────────────
# sms_xmlid reuses the customer template but sends to x_studio_email (WinSMS).
# Confirm the full name of the Rescheduled stage in Helpdesk > Config > Stages
# and update the key below if it differs.
STAGE_NOTIFY = {
    'Initial Entry': (
        'shd_warranty_notify.template_customer_initial',
        'shd_warranty_notify.template_customer_initial',
        None,
    ),
    'Allocated': (
        'shd_warranty_notify.template_customer_allocated',
        'shd_warranty_notify.template_customer_allocated',
        'shd_warranty_notify.template_sp_allocated',
    ),
    'Rescheduled/Appointment Pending': (       # ← UPDATE if name differs
        'shd_warranty_notify.template_customer_rescheduled',
        'shd_warranty_notify.template_customer_rescheduled',
        'shd_warranty_notify.template_sp_rescheduled',
    ),
    'Attended': (
        'shd_warranty_notify.template_customer_attended',
        'shd_warranty_notify.template_customer_attended',
        'shd_warranty_notify.template_sp_attended',
    ),
    'TestBay': (
        'shd_warranty_notify.template_customer_testbay',
        'shd_warranty_notify.template_customer_testbay',
        'shd_warranty_notify.template_sp_testbay',
    ),
    'Payments': (
        'shd_warranty_notify.template_customer_payments',
        'shd_warranty_notify.template_customer_payments',
        'shd_warranty_notify.template_sp_payments',
    ),
}


class HelpdeskTicketWarranty(models.Model):
    _inherit = 'helpdesk.ticket'

    # ── Recompute x_studio_email (WinSMS) from contact_number ───────────────
    # There is only one customer phone field (x_studio_contact_number).
    # We rebuild the WinSMS address whenever it changes.
    x_studio_email = fields.Char(
        string='Email2SMS',
        compute='_compute_email2sms',
        store=True,
        readonly=False,
    )

    @api.depends(F_CUST_TEL)
    def _compute_email2sms(self):
        for rec in self:
            tel = getattr(rec, F_CUST_TEL, '') or ''
            rec.x_studio_email = _build_winsms(tel)

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _shd_customer_display(self):
        """Best available customer display name."""
        cust = getattr(self, F_CUSTOMER, False)
        if cust:
            return cust.name or cust.display_name or ''
        return ''

    # ── Core dispatcher ──────────────────────────────────────────────────────

    def _shd_notify(self):
        for ticket in self:
            stage_name = (ticket.stage_id.name or '').strip()
            mapping = STAGE_NOTIFY.get(stage_name)
            if not mapping:
                _logger.debug(
                    'SHD notify: no mapping for stage %r (ticket %s)', stage_name, ticket.id
                )
                continue

            cust_xmlid, sms_xmlid, sp_xmlid = mapping

            warr_email = getattr(ticket, F_WARR_EMAIL, '') or ''
            sms_addr   = getattr(ticket, F_EMAIL2SMS,  '') or ''

            # 1. Real email → customer warranty email
            if cust_xmlid and warr_email:
                ticket._shd_send(cust_xmlid, warr_email, 'customer-email')

            # 2. SMS → WinSMS gateway (skip if same address as warranty email)
            if sms_xmlid and sms_addr and sms_addr != warr_email:
                ticket._shd_send(sms_xmlid, sms_addr, 'customer-sms')

            # 3. Email → Service Provider
            if sp_xmlid:
                sp = getattr(ticket, F_SP, False)
                sp_email = sp.email if sp else ''
                if sp_email:
                    ticket._shd_send(sp_xmlid, sp_email, 'sp-email')
                else:
                    _logger.warning(
                        'SHD notify: SP has no email — ticket %s stage %r',
                        ticket.id, stage_name,
                    )

    def _shd_send(self, xmlid: str, email_to: str, label: str = ''):
        try:
            tmpl = self.env.ref(xmlid)
            tmpl.send_mail(
                self.id,
                force_send=True,
                email_values={'email_to': email_to, 'recipient_ids': []},
            )
            _logger.info(
                'SHD [%s]: ticket %s stage=%r → %s',
                label, self.id, self.stage_id.name, email_to,
            )
        except Exception:
            _logger.exception(
                'SHD [%s]: FAILED ticket %s stage=%r → %s',
                label, self.id, self.stage_id.name, email_to,
            )

    # ── ORM hooks ────────────────────────────────────────────────────────────

    @api.model_create_multi
    def create(self, vals_list):
        tickets = super().create(vals_list)
        tickets._shd_notify()
        return tickets

    def write(self, vals):
        if 'stage_id' in vals:
            old_stages = {t.id: t.stage_id.id for t in self}
        result = super().write(vals)
        if 'stage_id' in vals:
            changed = self.filtered(lambda t: t.stage_id.id != old_stages.get(t.id))
            if changed:
                changed._shd_notify()
        return result
