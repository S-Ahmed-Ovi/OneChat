# Getting started with Acme Cloud

## Create your account

Sign up at acmecloud.example with your email address and choose a plan. We send a verification link to your email; the link is valid for 24 hours. Your hosting is ready within 5 minutes of the first payment.

## Connect your domain

To use a domain you registered elsewhere, change its nameservers at your registrar to:

- ns1.acmecloud.example
- ns2.acmecloud.example

Nameserver changes can take up to 48 hours to work everywhere. If you only want to point the website and keep email elsewhere, add an A record with the IP address shown in Websites > DNS instead.

## SSL certificates

Every website gets a free SSL certificate as soon as its domain points to Acme Cloud. Certificates are valid for 90 days and renew automatically 30 days before they expire. You do not need to do anything to renew them.

If a certificate fails to renew, check that the domain still points to Acme Cloud. You can also upload your own certificate in Websites > SSL.

## Email accounts

Create mailboxes in Email > Accounts. Each mailbox has 5 GB of space. Use these settings in mail apps:

| Setting | Value |
|---|---|
| Incoming server (IMAP) | mail.acmecloud.example, port 993, SSL |
| Outgoing server (SMTP) | mail.acmecloud.example, port 465, SSL |

## Staging sites

Growth and Business plans include a staging site: a private copy of your website for testing changes. Create one in Websites > Staging. When you are happy with the changes, click Push to live. Staging sites are not available on the Starter plan.

## Moving from another host

We move up to 3 websites for free on the Growth and Business plans. Starter customers can buy the priority migration service. Moves are usually done within 2 working days.
