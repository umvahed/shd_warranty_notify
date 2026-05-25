{
    'name': 'SHD Warranty Helpdesk Notifications',
    'version': '18.0.1.0.0',
    'summary': 'Stage-based email and SMS notifications for warranty helpdesk tickets',
    'category': 'Helpdesk',
    'author': 'SHD',
    'depends': ['helpdesk', 'mail'],
    'data': [
        'data/mail_templates.xml',
        'data/automated_actions.xml',
    ],
    'installable': True,
    'auto_install': False,
    'license': 'LGPL-3',
}
