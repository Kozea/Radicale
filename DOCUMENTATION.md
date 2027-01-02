# Documentation

## Translations of this page

* [Telugu](https://github.com/Kozea/Radicale/blob/master/docs/translations/DOCUMENTATION.te.md)

## Developer documentation

This file is the operator manual. The source layout, the on-disk data, the packages, CI, and the release steps are in [docs/README.md](docs/README.md).

## Getting started

#### About Radicale

Radicale is a small but powerful CalDAV (calendars, to-do lists) and CardDAV
(contacts) server, that:

* Shares calendars and contact lists through CalDAV, CardDAV and HTTP.
* Supports events, todos, journal entries and business cards.
* Works out-of-the-box, no complicated setup or configuration required.
* Offers flexible authentication options.
* Can limit access by authorization.
* Can secure connections with TLS.
* Works with many
  [CalDAV and CardDAV clients](#supported-clients).
* Stores all data on the file system in a simple folder structure.
* Can be extended with plugins.
* Is GPLv3-licensed free software.

#### Installation

Check

* [Tutorials](#tutorials)
* [Documentation](#documentation-1)
* [Wiki on GitHub](https://github.com/Kozea/Radicale/wiki)
* [Discussions on GitHub](https://github.com/Kozea/Radicale/discussions)
* [Open and already Closed Issues on GitHub](https://github.com/Kozea/Radicale/issues?q=is%3Aissue)

#### What's New?

Read the [Changelog on GitHub](https://github.com/Kozea/Radicale/blob/master/CHANGELOG.md).

## Tutorials

### Simple 5-minute setup

You want to try Radicale but only have 5 minutes free in your calendar?
Let's go right now and play a bit with Radicale!

The server, configured with settings from this section, only binds to localhost
(i.e. it is not reachable over the network), and you can log in with any username and password.
When everything works, you may get a local [client](#supported-clients)
and start creating calendars and address books.
If Radicale fits your needs, it may be time for some [basic configuration](#basic-configuration)
to support remote clients and desired authentication type.

For container deployment see hints below [Download/Docker](#docker).

Follow one of the chapters below depending on your operating system.

#### Linux / \*BSD

Hint: instead of downloading from PyPI, look for packages provided by your [distribution](#linux-distribution-packages).
They contain also startup scripts integrated into your distributions, that allow Radicale to run daemonized.

First, make sure that **python** 3.9 or later and **pip** are installed. On most distributions it should be
enough to install the package ``python3-pip``.

##### as normal user

Recommended only for testing - open a console and type:

```bash
# Run the following command to only install for the current user
python3 -m pip install --user --upgrade https://github.com/Kozea/Radicale/archive/master.tar.gz
```

If _install_ is not working and instead `error: externally-managed-environment` is displayed,
create and activate a virtual environment in advance.

```bash
python3 -m venv ~/venv
source ~/venv/bin/activate
```

and try to install with

```bash
python3 -m pip install --upgrade https://github.com/Kozea/Radicale/archive/master.tar.gz
```

Start the service manually, data is stored only for the current user

```bash
# Start, data is stored for the current user only
python3 -m radicale --storage-filesystem-folder=~/.var/lib/radicale/collections --auth-type none
```

##### as system user (or as root)

Alternatively, you can install and run as system user or as root (not recommended):

```bash
# Run the following command as root (not recommended) or non-root system user
# (the later may require --user in case dependencies are not available system-wide and/or virtual environment)
python3 -m pip install --upgrade https://github.com/Kozea/Radicale/archive/master.tar.gz
```

Start the service manually, with data stored in a system folder under `/var/lib/radicale/collections`:

```bash
# Start, data is stored in a system folder (requires write permissions to /var/lib/radicale/collections)
python3 -m radicale --storage-filesystem-folder=/var/lib/radicale/collections --auth-type none
```

#### Windows

The first step is to install Python. Go to
[python.org](https://python.org) and download the latest version of Python 3.
Then run the installer.
On the first window of the installer, check the "Add Python to PATH" box and
click on "Install now". Wait a couple of minutes, it's done!

Launch a command prompt and type:

```powershell
python -m pip install --upgrade https://github.com/Kozea/Radicale/archive/master.tar.gz
python -m radicale --storage-filesystem-folder=~/radicale/collections --auth-type none
```

##### Common

Success!!! Open <http://localhost:5232> in your browser!
You can log in with any username and password as no authentication is required by example option `--auth-type none`.
This is **INSECURE**, see [Configuration/Authentication](#auth) for more details.

Just note that default configuration for security reason binds the server to `localhost` (IPv4: `127.0.0.1`, IPv6: `::1`).
See [Addresses](#addresses) and [Configuration/Server](#server) for more details.

### Basic Configuration

Installation instructions can be found in the
[simple 5-minute setup](#simple-5-minute-setup) tutorial.

Radicale tries to load configuration files from `/etc/radicale/config` and
`~/.config/radicale/config`.
Custom paths can be specified with the `--config /path/to/config` command
line argument or the `RADICALE_CONFIG` environment variable.
Multiple configuration files can be separated by `:` (resp. `;` on Windows).
Paths that start with `?` are optional.

You should create a new configuration file at the desired location.
(If the use of a configuration file is inconvenient, all options can be
passed via command line arguments.)

All configuration options are described in detail in the
[Configuration](#configuration) section.

#### Authentication

In its default configuration since version 3.5.0, Radicale rejects all
authentication attempts by using config option `type = denyall` (introduced
with 3.2.2) as default until explicitly configured.

Versions before 3.5.0 did not check usernames or passwords at all, unless explicitly configured.
If such a server is reachable over a network, you should change this as soon as possible.

First a `users` file with all usernames and passwords must be created.
It can be stored in the same directory as the configuration file.

##### The secure way

The `users` file can be created and managed with
[htpasswd](https://httpd.apache.org/docs/current/programs/htpasswd.html):

Note: some OSes or distributions contain outdated versions of `htpasswd` (< 2.4.59) without
support for SHA-256 or SHA-512 (e.g. Ubuntu LTS 22).
In these cases, use `htpasswd`'s command line option `-B` for the  `bcrypt` hash method (recommended),
or stay with the insecure (not recommended) MD5 (default). SHA-1 (command line option `-s`) is not supported by Radicale.

Note: support of SHA-256 and SHA-512 was introduced with 3.1.9

```bash
# Create a new htpasswd file with the user "user1" using SHA-512 as hash method
$ htpasswd -5 -c /path/to/users user1
New password:
Re-type new password:
# Add another user
$ htpasswd -5 /path/to/users user2
New password:
Re-type new password:
```

Authentication can be enabled with the following configuration:

```ini
[auth]
type = htpasswd
htpasswd_filename = /path/to/users
htpasswd_encryption = autodetect
```

##### The simple but insecure way

Create the `users` file by hand with lines containing the username and
password separated by `:`. Example:

```htpasswd
user1:password1
user2:password2
```

Authentication can be enabled with the following configuration:

```ini
[auth]
type = htpasswd
htpasswd_filename = /path/to/users
# encryption method used in the htpasswd file
htpasswd_encryption = plain
```

#### Addresses

The default configuration binds the server to localhost. It cannot be reached
from other computers. This can be changed with the following configuration
options (IPv4 and IPv6):

```ini
[server]
hosts = 0.0.0.0:5232, [::]:5232
```

#### Storage

Data is stored in the folder `/var/lib/radicale/collections`. The path can
be changed with the following configuration:

```ini
[storage]
filesystem_folder = /path/to/storage
```

> **Security:** The storage folder shall not be readable by unauthorized users.
> Otherwise, they can read the calendar data and lock the storage.
> You can find OS dependent instructions in the
> [Running as a service](#running-as-a-service) section.

#### Limits

Radicale enforces limits on the maximum number of parallel connections,
the maximum file size (important for contacts with big photos) and the rate of
incorrect authentication attempts. Connections are terminated after a timeout.
The default values should be fine for most scenarios.

```ini
[server]
max_connections = 20
# 100 Megabyte
max_content_length = 100000000
# 10 Megabyte (>= 3.5.10)
max_resource_size = 10000000
# 30 seconds
timeout = 30

[auth]
# Average delay after failed login attempts in seconds
# Also used for invalid/not-existing/not-enabled share-by-token (>= 3.7.0)
delay = 1
```

### Running as a service

The method to run Radicale as a service depends on your host operating system.
Follow one of the chapters below depending on your operating system and
requirements.

#### Linux with systemd system-wide

Recommendation: check support by [Linux Distribution Packages](#linux-distribution-packages)
instead of manual setup / initial configuration.

Create the **radicale** user and group for the Radicale service by running (as `root`):
```bash
useradd --system --user-group --home-dir / --shell /sbin/nologin radicale
```

The storage folder must be made writable by the **radicale** user by running (as `root`):
```bash
mkdir -p /var/lib/radicale/collections && chown -R radicale:radicale /var/lib/radicale/collections
```

If a dedicated cache folder is configured (see option [filesystem_cache_folder](#filesystem_cache_folder)),
it also must be made writable by **radicale**. To achieve that, run (as `root`):
```bash
mkdir -p /var/cache/radicale && chown -R radicale:radicale /var/cache/radicale
````

> **Security:** The storage shall not be readable by others.
> To make sure this is the case, run (as `root`):
> ```bash
> chmod -R o= /var/lib/radicale/collections
> ```

Copy the example file `radicale.service` from sub-directory `contrib/systemd`
to `/etc/systemd/system/radicale.service` and modify to your local needs if required.

The unit is hardened with systemd sandboxing:

* Radicale can write only to `/var/lib/radicale/` and `/var/cache/radicale/`.
  Add other storage paths to `ReadWritePaths=`.
* A storage [hook](#hook) runs in the same sandbox. System calls such as
  `chown` or `ioprio_set` (`ionice`) fail with `Operation not permitted`.
* `SystemCallFilter=` requires systemd 239 or newer. Some directives need up
  to systemd 247 and are ignored with a warning on older versions.
* Override settings with `systemctl edit radicale`.

In this system-wide implementation, Radicale will load the configuration from the file `/etc/radicale/config`.

To enable and manage the service run:

```bash
# Enable the service
systemctl enable radicale
# Start the service
systemctl start radicale
# Check the status of the service
systemctl status radicale
# View all log messages
journalctl --unit radicale.service
```

#### Linux with systemd as a user

Create the file `~/.config/systemd/user/radicale.service`:

```ini
[Unit]
Description=A simple CalDAV (calendar) and CardDAV (contact) server

[Service]
ExecStart=/usr/bin/env python3 -m radicale
Restart=on-failure

[Install]
WantedBy=default.target
```

This is a minimal unit. The hardened `contrib/systemd/radicale.service` is
for the system-wide setup above and does not work as a user unit.

In this user-specific configuration, Radicale will load the configuration from
the file `~/.config/radicale/config`.
You should set the configuration option `filesystem_folder` in the `storage`
section to something like `~/.var/lib/radicale/collections`.

To enable and manage the service run:

```bash
# Enable the service
systemctl --user enable radicale
# Start the service
systemctl --user start radicale
# Check the status of the service
systemctl --user status radicale
# View all log messages
journalctl --user --unit radicale.service
```

#### Windows with "NSSM - the Non-Sucking Service Manager"

First install [NSSM](https://nssm.cc/) and start `nssm install` in a command
prompt. Apply the following configuration:

* Service name: `Radicale`
* Application
  * Path: `C:\Path\To\Python\python.exe`
  * Arguments: `-m radicale --config C:\Path\To\Config`
* I/O redirection
  * Error: `C:\Path\To\Radicale.log`

> **Security:** Be aware that the service runs in the local system account,
> you might want to change this. Managing user accounts is beyond the scope of
> this manual. Also, make sure that the storage folder and log file is not
> readable by unauthorized users.

The log file might grow very big over time, you can configure file rotation
in **NSSM** to prevent this.

The service is configured to start automatically when the computer starts.
To start the service manually open **Services** in **Computer Management** and
start the **Radicale** service.

### Reverse Proxy

When a reverse proxy is used, and Radicale should be made available at a path
below the root (such as `/radicale/`), then this path must be provided via
the `X-Script-Name` header (without a trailing `/`). The proxy must remove
the location from the URL path that is forwarded to Radicale. If Radicale
should be made available at the root of the web server (in the nginx case
using `location /`), then the setting of the `X-Script-Name` header should be
removed from the example below.

Example **nginx** configuration extension:

See also for latest examples: https://github.com/Kozea/Radicale/tree/master/contrib/nginx/

```nginx
location /radicale/ { # The trailing / is important!
    proxy_pass        http://localhost:5232;
    proxy_set_header  X-Script-Name /radicale;
    proxy_set_header  X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header  X-Forwarded-Host $host;
    proxy_set_header  X-Forwarded-Port $server_port;
    proxy_set_header  X-Forwarded-Proto $scheme;
    proxy_set_header  Host $http_host;
    proxy_pass_header Authorization;
}
```

Example **Caddy** configuration extension:

See also for latest examples: https://github.com/Kozea/Radicale/tree/master/contrib/caddy/

```
handle_path /radicale/* {
    uri strip_prefix /radicale
    reverse_proxy localhost:5232 {
        # replace "HOST" with configured hostname of URL (FQDN) in client
        header_up Host HOST
        # replace "PORT" with configured port of URL in client
        header_up X-Forwarded-Port PORT
    }
}
```

Example **Apache** configuration extension:

See also for latest examples: https://github.com/Kozea/Radicale/tree/master/contrib/apache/

```apache
RewriteEngine On
RewriteRule ^/radicale$ /radicale/ [R,L]

<Location "/radicale/">
    ProxyPass        http://localhost:5232/ retry=0
    ProxyPassReverse http://localhost:5232/
    RequestHeader    set X-Script-Name /radicale
    RequestHeader    set X-Forwarded-Port "%{SERVER_PORT}s"
    RequestHeader    set X-Forwarded-Proto expr=%{REQUEST_SCHEME}
    <IfVersion >= 2.4.40>
    Proxy100Continue Off
    </IfVersion>
</Location>
```

Example **Apache .htaccess** configuration:

```apache
DirectoryIndex disabled
RewriteEngine On
RewriteRule ^(.*)$ http://localhost:5232/$1 [P,L]

# Set to directory of .htaccess file:
RequestHeader set X-Script-Name /radicale
RequestHeader set X-Forwarded-Port "%{SERVER_PORT}s"
RequestHeader unset X-Forwarded-Proto
<If "%{HTTPS} =~ /on/">
RequestHeader set X-Forwarded-Proto "https"
</If>
```

Example **lighttpd** configuration:

```lighttpd
server.modules += ( "mod_proxy" , "mod_setenv" )

$HTTP["url"] =~ "^/radicale/" {
  proxy.server = ( "" => (( "host" => "127.0.0.1", "port" => "5232" )) )
  setenv.add-request-header = ( "X-Script-Name" => "/radicale" )
}
```

Be reminded that Radicale's default configuration enforces limits on the
maximum number of parallel connections, the maximum file size and the rate of
incorrect authentication attempts. Connections are terminated after a timeout.

#### HTTP/2 to the backend

The examples above forward to Radicale over HTTP/1.x. The built-in server
answers HTTP/1.0 and closes after each request; with `type = hypercorn` (see
[Configuration/Server](#server)) the hop keeps connections alive instead, and it
can speak **HTTP/2 over cleartext (H2C)** on the same socket: the connection
starts with the HTTP/2 client preface, so a proxy configured to use HTTP/2 for
this upstream gets it without terminating TLS itself.

The reason to prefer it is request smuggling. Smuggling needs a connection that
carries more than one request, and two peers that disagree on where the first
one ends: most commonly a `Content-Length` header pulling against a
`Transfer-Encoding` header, or duplicate `Transfer-Encoding` headers that the
two peers combine or drop differently. HTTP/2 leaves nothing to disagree
about — every frame carries its own length, a request ends at an explicit
end-of-stream, and a `content-length` that contradicts the data is a stream
error (RFC 9113). The hop that changes is the last one, so no HTTP/1.1
downgrade is introduced, and the client-side hop is unchanged: this removes
the ambiguity on one hop, not on the path end to end.

With `ssl = True` `hypercorn` serves HTTP/2 over TLS by ALPN too, so the
encrypted hop described under [Secure connection between Radicale and the
reverse proxy](#secure-connection-between-radicale-and-the-reverse-proxy) can
use it; the proxy still has to be told to use HTTP/2 for that upstream.

`type = builtin` stays the default, so a proxy that forwards to it keeps working
exactly as before.

#### Manage user accounts with the reverse proxy

Set the configuration option `type` in the `auth` section to
`http_x_remote_user`.
Radicale uses the username provided in the `X-Remote-User` HTTP header and
disables its internal HTTP authentication.

Example **nginx** configuration:

```nginx
location /radicale/ {
    proxy_pass           http://localhost:5232/;
    proxy_set_header     X-Script-Name /radicale;
    proxy_set_header     X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header     X-Remote-User $remote_user;
    proxy_set_header     Host $http_host;
    auth_basic           "Radicale - Password Required";
    auth_basic_user_file /etc/nginx/htpasswd;
}
```

Example **Caddy** configuration:

```
handle_path /radicale/* {
    uri strip_prefix /radicale
    basicauth {
        USER HASH
    }
    reverse_proxy localhost:5232 {
        header_up X-Script-Name /radicale
        header_up X-remote-user {http.auth.user.id}
    }
}
```

Example **Apache** configuration:

```apache
RewriteEngine On
RewriteRule ^/radicale$ /radicale/ [R,L]

<Location "/radicale/">
    AuthType     Basic
    AuthName     "Radicale - Password Required"
    AuthUserFile "/etc/radicale/htpasswd"
    Require      valid-user

    ProxyPass        http://localhost:5232/ retry=0
    ProxyPassReverse http://localhost:5232/
    <IfVersion >= 2.4.40>
    Proxy100Continue Off
    </IfVersion>
    RequestHeader    set X-Script-Name /radicale
    RequestHeader    set X-Remote-User expr=%{REMOTE_USER}
</Location>
```

Example **Apache .htaccess** configuration:

```apache
DirectoryIndex disabled
RewriteEngine On
RewriteRule ^(.*)$ http://localhost:5232/$1 [P,L]

AuthType     Basic
AuthName     "Radicale - Password Required"
AuthUserFile "/etc/radicale/htpasswd"
Require      valid-user

# Set to directory of .htaccess file:
RequestHeader set X-Script-Name /radicale
RequestHeader set X-Remote-User expr=%{REMOTE_USER}
```

> **Security:** Untrusted clients should not be able to access the Radicale
> server directly. Otherwise, they can authenticate as any user by simply
> setting related HTTP header. This can be prevented by listening to the
> loopback interface only or local firewall rules.

#### Secure connection between Radicale and the reverse proxy

SSL certificates can be used to encrypt and authenticate the connection between
Radicale and the reverse proxy. First you need to generate a certificate for
Radicale and a certificate for the reverse proxy. The following commands
generate self-signed certificates. You will be asked to enter additional
information about the certificate, these values do not really matter, and you can
keep the defaults.

```bash
openssl req -x509 -newkey rsa:4096 -keyout server_key.pem -out server_cert.pem \
        -nodes -days 9999
openssl req -x509 -newkey rsa:4096 -keyout client_key.pem -out client_cert.pem \
        -nodes -days 9999
```

Use the following configuration for Radicale:

```ini
[server]
ssl = True
certificate = /path/to/server_cert.pem
key = /path/to/server_key.pem
certificate_authority = /path/to/client_cert.pem
```

If you are using the Let's Encrypt Certbot, the configuration should look similar to this:

```ini
[server]
ssl = True
certificate = /etc/letsencrypt/live/{Your Domain}/fullchain.pem
key = /etc/letsencrypt/live/{Your Domain}/privkey.pem
```

Example **nginx** configuration:

```nginx
location /radicale/ {
    proxy_pass https://localhost:5232/;
    ...
    # Place the files somewhere nginx is allowed to access (e.g. /etc/nginx/...).
    proxy_ssl_certificate         /path/to/client_cert.pem;
    proxy_ssl_certificate_key     /path/to/client_key.pem;
}
```

### WSGI Server

Radicale is compatible with the WSGI specification.

A configuration file can be set with the `RADICALE_CONFIG` environment
variable, otherwise no configuration file is loaded and the default
configuration is used.

Example **uWSGI** configuration:

```ini
[uwsgi]
http-socket = 127.0.0.1:5232
processes = 8
plugin = python3
module = radicale
env = RADICALE_CONFIG=/etc/radicale/config
```

Example **Gunicorn** configuration:

```bash
gunicorn --bind '127.0.0.1:5232' --env 'RADICALE_CONFIG=/etc/radicale/config' \
         --workers 8 radicale
```

#### Manage user accounts with the WSGI server

Set the configuration option `type` in the `auth` section to `remote_user`.
This way Radicale uses the username provided by the WSGI server and disables
its internal authentication over HTTP.

### Versioning collections with Git

This tutorial describes how to keep track of all changes to calendars and
address books with **git** (or any other version control system).

The repository must be initialized in the collection base directory
of the user running `radicale` daemon.

```bash
## assuming "radicale" user is starting "radicale" service
# change to user "radicale"
su -l -s /bin/bash radicale

# change to collection base directory defined in [storage] -> filesystem_folder
#  assumed here /var/lib/radicale/collections
cd /var/lib/radicale/collections

# initialize git repository
git init

# set user and e-mail, here minimum example
git config user.name "$USER"
git config user.email "$USER@$HOSTNAME"

# define ignore of cache/lock/tmp files
cat <<'END' >.gitignore
.Radicale.cache
.Radicale.lock
.Radicale.tmp-*
END
```

The configuration option `hook` in the `storage` section must be set to
the following command:

```bash
git add -A && (git diff --cached --quiet || git commit -m "Changes by \"%(user)s\"")
```

The command gets executed after every change to the storage and commits
the changes into the **git** repository.

Log of `git` can be investigated using

```bash
su -l -s /bin/bash radicale
cd /var/lib/radicale/collections
git log
```

In case of problems, make sure you run radicale with ``--debug`` switch and
inspect the log output. For more information, please visit
[section on logging](#logging-overview).

Reason for problems can be
 - SELinux status -> check related audit log
 - problematic file/directory permissions
 - command is not fond or cannot be executed or argument problem

### Backup, Restore, and Migration

Calendars, address books, and their configuration can be copied to another
directory or host. The steps below describe what to save and how to bring it
back safely.

#### What to back up

Back up the storage folder (`[storage] filesystem_folder`, default
`/var/lib/radicale/collections`) as a whole, including the
`.Radicale.props` files in each collection folder and, when collection
sharing is enabled, the sharing database (`[sharing] database_path`, default
`(filesystem_folder)/collection-db/sharing.csv` or
`(filesystem_folder)/collection-db/files`).

Also back up the configuration (`/etc/radicale/config`, or `./config` for the
Docker image), the htpasswd file (or the `.env` file holding `RADICALE_USERS`
for Docker Compose), and any dedicated cache folder configured with
`filesystem_cache_folder`.

The following transient or regenerable paths do not need to be archived:

* `.Radicale.lock`
* `.Radicale.cache` inside collections and a separate `filesystem_cache_folder`
* `.Radicale.tmp-*`

#### Taking a consistent snapshot

Either stop Radicale (or the container) before copying the files, or hold a
shared lock on the storage while archiving. The storage is always locked with
exclusive access while the `hook` runs.

```bash
su -l -s /bin/bash radicale
flock --shared /var/lib/radicale/collections/.Radicale.lock \
  tar -czf /tmp/radicale-backup.tar.gz -C /var/lib/radicale collections
```

#### Restoring and migrating to a new host

1. Stop Radicale on the old host and perform a final backup as described
   above.
2. Install Radicale and restore the configuration, users file, and storage
   folder on the new host.
3. Make sure ownership and permissions match the user Radicale runs as. For
   native installs this is usually `radicale:radicale` with
   `chmod -R o=` on the storage folder.

   ```bash
   chown -R radicale:radicale /var/lib/radicale/collections
   chmod -R o= /var/lib/radicale/collections
   ```

   The official container image runs as user `radicale` (UID 1000, GID 1000).
   When restoring an archive as `root`, extract it with `tar -p` or fix
   ownership afterwards, including `./data` and any cache folder:

   ```bash
   chown -R 1000:1000 ./data
   ```

4. Verify the restored data before clients sync again:

   ```bash
   radicale --verify-storage
   radicale --verify-sharing
   ```

   `--verify-sharing` is only needed when collection sharing is enabled
   (`>= 3.7.0`).
5. Start Radicale on the new host and update DNS or client URLs. Clients
   should keep using the same user names and collection paths so their
   existing synchronization state stays valid.

## Documentation

### Options

#### General Options

##### --version

Print version

##### --verify-storage

Verification of local collections storage

##### --verify-item <file>

_(>= 3.6.0)_

Verification of a particular item file

##### --verify-sharing

_(>= 3.7.0)_

Verification of local sharing database

##### --push-rotate-key

_(>= 3.9.4)_

Replace the WebDAV-Push VAPID key, then exit. Each distinct push target of
the unexpired registrations gets a message that tells the client to register
again; it is sent with the old key. Then all registrations are removed (they
are bound to the old key) and a new key is written. The old key is kept as
`vapid_private.pem.old` in the `.Radicale.push` folder of the storage; a
second rotation overwrites that file. The number of clients told is printed,
and a warning is logged that a running server keeps the old key until it is
restarted. A failed message is logged and the rotation goes on. It exits with
a non-zero status if push is not enabled or on an error.

Stop Radicale before the rotation and start it again after it: a running
server keeps the old key in memory, and a client that registers meanwhile
registers for the old key. If the command is interrupted before the new key
is written, run it again.

##### -C|--config <file>

Load one or more specified config file(s)

##### -D|--debug

Turns log level to debug

#### Configuration Options

Each supported option from config file can be provided/overridden by command line
replacing `_` with `-` and prepending the section followed by a `-`, e.g.

```
[logging]
backtrace_on_debug = False
```

can be enabled using `--logging-backtrace-on-debug=true` on command line.

### Configuration

Radicale can be configured with a configuration file or with
command line arguments.

Configuration files have INI-style syntax comprising key-value pairs
grouped into sections with section headers enclosed in brackets.
They are read as UTF-8 (a leading BOM is ignored).

An example configuration file looks like:

```ini
[server]
# Bind all addresses
hosts = 0.0.0.0:5232, [::]:5232

[auth]
type = htpasswd
htpasswd_filename = ~/.config/radicale/users
htpasswd_encryption = autodetect

[storage]
filesystem_folder = ~/.var/lib/radicale/collections
```

Radicale tries to load configuration files from `/etc/radicale/config` and
`~/.config/radicale/config`.
Custom paths can be specified with the `--config /path/to/config` command
line argument or the `RADICALE_CONFIG` environment variable.
Multiple configuration files can be separated by `:` (resp. `;` on Windows).
Paths that start with `?` are optional.

The same example configuration via command line arguments looks like:

```bash
python3 -m radicale --server-hosts 0.0.0.0:5232,[::]:5232 \
        --auth-type htpasswd --auth-htpasswd-filename ~/.config/radicale/users \
        --auth-htpasswd-encryption autodetect
```

Add the argument `--config ""` to stop Radicale from loading the default
configuration files. Run `python3 -m radicale --help` for more information.

You can also use command-line options in startup scripts as shown in the following examples:

```bash
## simple variable containing multiple options
RADICALE_OPTIONS="--logging-level=debug --config=/etc/radicale/config --logging-request-header-on-debug --logging-rights-rule-doesnt-match-on-debug"
/usr/bin/radicale $RADICALE_OPTIONS

## variable as array method #1
RADICALE_OPTIONS=("--logging-level=debug" "--config=/etc/radicale/config" "--logging-request-header-on-debug" "--logging-rights-rule-doesnt-match-on-debug")
/usr/bin/radicale ${RADICALE_OPTIONS[@]}

## variable as array method #2
RADICALE_OPTIONS=()
RADICALE_OPTIONS+=("--logging-level=debug")
RADICALE_OPTIONS+=("--config=/etc/radicale/config")
/usr/bin/radicale ${RADICALE_OPTIONS[@]}
```

The following describes all configuration sections and options.

#### [server]

The configuration options in this section are only relevant in standalone
mode; they are ignored, when Radicale runs on WSGI.

##### type

_(>= 3.9.0)_

The server to run: `builtin` (the default), `hypercorn` or `cheroot`.

The built-in server is meant for **local testing, not for production**: it
answers HTTP/1.0 and closes after each request, and logs a warning at startup
saying so. For production use `cheroot` or `hypercorn` (or a WSGI server, see
[WSGI](#wsgi-server)). `hypercorn`
keeps connections alive and also serves **HTTP/2 over cleartext (H2C)** on the
same socket, which is what a reverse proxy in front of Radicale needs to speak
HTTP/2 without terminating TLS itself; it is an optional dependency, installed
with the `h2` extra using `pip install radicale[h2]` or by underlying
OS (package name: 'python3-hypercorn'), supported version: hypercorn>=0.17.
Asking for it when it is not installed fails with an error
naming the extra instead of falling back to the built-in server.

With `hypercorn` the TLS options are used as they are (`ssl`, `certificate`,
`key`, `certificate_authority`, `ciphersuite`) and `max_content_length` is
handed over to it — without that, hypercorn's own WSGI body limit of 16 Mbyte
would answer a larger request with `400` before Radicale sees it. Two details
change: `protocol` is **ignored** (hypercorn sets its own TLS versions, TLSv1.2
at the minimum) and an unset `ciphersuite` means hypercorn's default cipher
list rather than the system one. `max_connections` and `timeout` configure the
built-in server only, and a request that is still in flight is given three
seconds when the server stops.

`cheroot` is the pure-Python HTTP/1.1 server of CherryPy, with keep-alive, a
thread pool and native TLS through the standard `ssl` module. It is an optional
dependency, installed with the `cheroot` extra using
`pip install radicale[cheroot]` or by underlying OS (package name:
'python3-cheroot'), supported version: cheroot>=8.5.0. Asking for it when it is
not installed fails with an error naming the extra. With `cheroot` all the TLS
options are honoured (`protocol` and `ciphersuite` included), `max_connections`
is the size of its thread pool and `timeout` its socket timeout; a host name
is bound on every address it resolves to, and a failure to bind one of them is
logged while the others are served, as with the built-in server. On PyPy,
TLS requests can fail intermittently with `cheroot` until PyPy has the fix of
[pypy/pypy#5634](https://github.com/pypy/pypy/issues/5634).

Default: `builtin`

##### hosts

A comma separated list of addresses that the server will bind to. A host name
is bound on every address it resolves to, as with the built-in server; with
`hypercorn` a failure to bind one of them stops the server, while the built-in
one logs it and serves the others.

Default: `localhost:5232`

Note: while server type `builtin` has internal support for handling IPv4 and IPv6 binding
 separate, `hypercorn` hasn't as of now. Following config runs into error
message

```ini
[server]
type = hypercorn
hosts = [::]:5232,0.0.0.0:5232
```
while having (here OS Linux):
``` bash
# Sysctl status:
sysctl net.ipv6.bindv6only
net.ipv6.bindv6only = 0
```
Solutions:
 - reduce `hosts` config to IPv4 or IPv6 only
 - adjust toggle on OS Linux by `sysctl -w net.ipv6.bindv6only=1` (don't forget to make this permanent)

##### max_connections

The maximum number of parallel connections. Set to `0` to disable the limit.

See also concurrency limiter settings in the `[auth]` section.

Default: `8`

##### delay_on_error

_(>= 3.7.0)_

Base delay in case of error 5xx response (seconds)

Default: `1`

##### max_content_length

The maximum size of the request body. (bytes)

Default: `100000000` (100 Mbyte)

In case of using a reverse proxy in front of check also there related option.

##### max_resource_size

_(>= 3.5.10)_

The maximum size of a resource. (bytes)

Default: `10000000` (10 Mbyte)

Limited to 80% of max_content_length to cover plain base64 encoded payload.

Announced to clients requesting "max-resource-size" via PROPFIND.

##### max_vevent_rrule_occurrence

_(>= 3.7.8)_

The maximum of occurrence by an rrule of a vevent.
Large time frames defined in RRULE by COUNT or UNTIL could
generate a lot of occurrences based on the time frame supplied. This
setting limits the lookup to prevent potential denial of service
attacks on large time frames. If the limit is reached, an HTTP error
is thrown instead of accepting the item.

Default: `10000`

##### timeout

Socket timeout. (seconds)

This is the timeout for the connections of clients to Radicale. The timeout
for the connections of Radicale to an authentication server is
`[auth] server_timeout`.

Default: `30`

##### ssl

Enable transport layer encryption.

Default: `False`

##### certificate

Path of the SSL certificate.

Default: `/etc/ssl/radicale.cert.pem`

##### key

Path to the private key for SSL. Only effective if `ssl` is enabled.

Default: `/etc/ssl/radicale.key.pem`

##### certificate_authority

Path to the CA certificate for validating client certificates. This can be used
to secure TCP traffic between Radicale and a reverse proxy. If you want to
authenticate users with client-side certificates, you also have to write an
authentication plugin that extracts the username from the certificate.

Default: (unset)

##### protocol

_(>= 3.3.1)_

Accepted SSL protocol (maybe not all supported by underlying OpenSSL version)
Example for secure configuration: ALL -SSLv3 -TLSv1 -TLSv1.1
Format: Apache SSLProtocol list (from "mod_ssl")

Default: (system default)

##### ciphersuite

_(>= 3.3.1)_

Accepted SSL ciphersuite (maybe not all supported by underlying OpenSSL version)
Example for secure configuration: DHE:ECDHE:-NULL:-SHA
Format: OpenSSL cipher list (see also "man openssl-ciphers")

Default: (system-default)

##### script_name

_(>= 3.5.0)_

Strip script name from URI if called by reverse proxy

Default: (taken from HTTP_X_SCRIPT_NAME or SCRIPT_NAME)

##### validate_user_value

_(>= 3.7.2)_

Validate user value content

Available types are:
* `none`
* `minimal` (control and some special chars)
* `unicode-letter` (unicode letters)
* `no-unicode` (no character above U+00FF: Latin-1 characters such as `é` pass, the special chars of `minimal` are only checked if the storage cannot store them)
* `strict` (reduced ASCII set)

`no-unicode` is accepted since 3.9.4. `unicode-none` is an alias of it: up to 3.9.3 it was the only accepted spelling and behaved like `none`. Now users with a character above U+00FF in the name can no longer log in (`401`); set `none` to keep the former behaviour.

Default: `minimal`

##### validate_path_value

_(>= 3.7.2)_

Validate path value content

* `none`
* `minimal` (control and some special chars)
* `unicode-letter` (unicode letters)
* `no-unicode` (no character above U+00FF: Latin-1 characters such as `é` pass, the special chars of `minimal` are only checked if the storage cannot store them)
* `strict` (reduced ASCII set)

`no-unicode` is accepted since 3.9.4. `unicode-none` is an alias of it: up to 3.9.3 it was the only accepted spelling and behaved like `none`. Now requests addressing an existing collection or item with a character above U+00FF in the name by its own URL are refused (`400`); set `none` to keep the former behaviour.

Default: `minimal`

#### [encoding]

##### request

Encoding for responding requests.

Default: `utf-8`

##### stock

Encoding for storing local collections

Default: `utf-8`

#### [auth]

##### type

The method to verify usernames and passwords.

Available types are:

* `none`  
  Just allows all usernames and passwords.

* `denyall`  _(>= 3.2.2)_  
  Just denies all usernames and passwords.

* `htpasswd`  
  Use an
  [Apache htpasswd file](https://httpd.apache.org/docs/current/programs/htpasswd.html)
  to store usernames and passwords.

* `remote_user`  
  Takes the username from the `REMOTE_USER` environment variable and disables
  Radicale's internal HTTP authentication. This can be used to provide the
  username from a WSGI server which authenticated the client upfront.
  Requires validation, otherwise clients can supply the header themselves,
  which then is unconditionally trusted.

* `http_remote_user` _(>= 3.5.9)_
  Takes the username from the Remote-User HTTP header `HTTP_REMOTE_USER` and disables
  Radicale's internal HTTP authentication. This can be used to provide the
  username from a reverse proxy which authenticated the client upfront.
  Requires validation, otherwise clients can supply the header themselves,
  which then is unconditionally trusted.

* `http_x_remote_user`  
  Takes the username from the X-Remote-User HTTP header `HTTP_X_REMOTE_USER` and disables
  Radicale's internal HTTP authentication. This can be used to provide the
  username from a reverse proxy which authenticated the client upfront.
  Requires validation, otherwise clients can supply the header themselves,
  which then is unconditionally trusted.

* `ldap` _(>= 3.3.0)_  
  Use a LDAP or AD server to authenticate users by relaying credentials from clients and handle results.

  User groups are supported. Requires group/type=`from_auth` _(>= 3.8.0)_.

* `dovecot` _(>= 3.3.1)_  
  Use a Dovecot server to authenticate users by relaying credentials from clients and handle results.

* `imap` _(>= 3.4.1)_  
  Use an IMAP server to authenticate users by relaying credentials from clients and handle results.

* `oauth2` _(>= 3.5.0)_  
  Use an OAuth2 server to authenticate users by relaying credentials from clients and handle results.
  OAuth2 authentication (SSO) directly on client is not supported. Use herefore `http_x_remote_user`
  in combination with SSO support in reverse proxy (e.g. Apache+mod_auth_openidc).

  The installation of Python's **requests** module is required for this to work
  (`pip install radicale[oauth2]`, or an OS-wide installation of the
  distribution package, e.g. `python3-requests`).

* `pam` _(>= 3.5.0)_  
  Use local PAM to authenticate users by relaying credentials from client and handle result.

  User groups are supported _(>= 3.8.0)_

When using the web UI with authentication handled by the browser or reverse proxy
(e.g. header-based auth, OIDC redirects), set [`prefer_browser_login`](#prefer_browser_login)
to `True` to skip the login page.

Default: `none` _(< 3.5.0)_ / `denyall` _(>= 3.5.0)_

##### cache_logins

_(>= 3.4.0)_

Cache successful/failed logins to reduce repeated requests to authentication backends.
Once expired, an entry can no longer be reused. However, expired entries may remain in memory
until a later request triggers cleanup.

To more effectively reduce backend load, set `concurrency_limit_enabled` to `True` (see below).
Without the limiter, requests with the same credentials can call the backend independently if
they arrive before a result is cached.

When both `cache_logins` and  `concurrency_limit_enabled` are `True`, only one backend
verification per credential set will run at a time. Subsequent requests will wait until the first
request finishes. If the first request successfully populated the cache, the later requests will
then use the cached result. Requests that find a cache hit on arrival will bypass the limiter.
For this to work, none of the cache expiries or capacities should be set to `0`. Furthermore,
`concurrency_wait_timeout` should be longer than the maximum expected duration of a backend
authentication, so requests have enough time to wait for cache population without timing out
and receiving a temporary authentication error.

Default: `False`

Note that certain options (e.g. setting expiry and/or capacity for both caches to
`0` or using a backend that does not require caching, e.g., `remote_user`) will
automatically disable the cache even when `cache_logins`  is set to `True`.

##### cache_successful_logins_expiry

_(>= 3.4.0)_

Expiration time of caching successful logins in seconds

Default: `15`

##### cache_failed_logins_expiry

_(>= 3.4.0)_

Expiration time of caching failed logins in seconds

Default: `90`

##### cache_successful_logins_max_count

_(>= 3.9.3)_

Maximum number of successful logins that can be stored in the cache at the same time. When the cache
reaches capacity and a new item needs to be stored, the oldest item will be evicted even if it is not
yet expired. Setting this option to zero will deactivate caching of successful logins.

Note that this option limits the number of cache entries, not directly the amount of memory. A size
of <1kB per entry can usually be expected, but long usernames and membership in several groups can
lead to higher memory consumption per entry.

Default: `1000`

##### cache_failed_logins_max_count

_(>= 3.9.3)_

Maximum number of failed logins that can be stored in the cache at the same time. When the cache
reaches capacity and a new item needs to be stored, the oldest item will be evicted even if it is not
yet expired. Setting this option to zero will deactivate caching of failed logins.

Default: `1000`

##### concurrency_limit_enabled

Limit the number of requests that can check passwords concurrently.
Each authentication instance has its own limits.

Default: `False`

##### concurrency_total_limit

Maximum number of requests that can be waiting for or performing a backend authentication check
at the same time. When this limit is reached, a new request that needs a backend check receives
a temporary authentication error, which bypasses execution-time padding, so the server stays
responsive. Login cache (see `cache_logins`) hits bypass this limit.

Set this below `[server] max_connections`, so there is capacity to actually reject additional
requests in this manner and to process requests with cached credentials.

Default: `6`

##### concurrency_active_limit

Maximum number of requests that can be performing a backend authentication check at the same
time. When this limit is reached but `concurrency_total_limit` is not, further requests will
wait until a previous authentication backend call returns.

Default: `4`

##### concurrency_per_user_limit

Maximum number of simultaneous backend password checks for one normalized login name
(regardless of the password supplied).

Default: `2`

##### concurrency_wait_timeout

Maximum time in seconds a request may wait for permission to start a backend check.
A request that has already called the backend can continue past this timeout.
A request that times out while waiting will receive a temporary authentication error.

Set to `0` to allow only immediate admission. When `cache_logins` is enabled, it is
recommended to set a timeout that is longer than the maximum expected duration of a
backend authentication call.

Default: `5.0`

##### htpasswd_filename

Path to the htpasswd file.

Default: `/etc/radicale/users`

##### htpasswd_encryption

The encryption method that is used in the htpasswd file. Use
[htpasswd](https://httpd.apache.org/docs/current/programs/htpasswd.html)
or similar to generate this file.

Available methods:

* `plain`  
  Passwords are stored in plaintext.
  This is not recommended as it is obviously **insecure!**
  The htpasswd file for this can be created by hand and looks like:

  ```htpasswd
  user1:password1
  user2:password2
  ```

* `bcrypt`  
  This uses a modified version of the Blowfish stream cipher, which is considered very secure.
  The installation of Python's **bcrypt** module is required for this to work.

* `md5`  
  Use an iterated MD5 digest of the password with salt (nowadays insecure).

* `sha256` _(>= 3.1.9)_  
  Use an iterated SHA-256 digest of the password with salt.

* `sha512` _(>= 3.1.9)_  
  Use an iterated SHA-512 digest of the password with salt.

* `argon2` _(>= 3.5.3)_  
  Use an iterated ARGON2 digest of the password with salt.
  The installation of Python's **argon2-cffi** module is required for this to work.

* `autodetect` _(>= 3.1.9)_  
  Automatically detect the encryption method used per user entry.
  A value that matches none of the hash methods above is compared as plaintext,
  unless it is marked as a hash _(>= 3.9.4)_: it starts, optionally after
  whitespace, with `$<id>$` (like `$y$...`, `$1$...`; `<id>` starts with a letter
  or digit, followed by letters, digits and `_,=-`) or with `{<scheme>}` (like
  `{SHA}...`; `<scheme>` starts with a letter or digit, followed by letters,
  digits and `._-`), and at least one more character follows.
  Such an entry is of an unsupported method (e.g. yescrypt, SHA-1, md5-crypt)
  or malformed (also: whitespace in front of a hash): the login is rejected
  with an error in the log. The same applies to a BCRYPT hash longer than
  60 characters. These entries are reported with a warning when the file is
  read on start (and when it is read again with `htpasswd_cache`). Before, the
  stored hash itself was accepted as the password of that user.
  Create such entries again with a supported method.
  A plaintext password that starts this way is rejected as well: it has to be
  stored hashed, or `htpasswd_encryption = plain` has to be used.
  A valid MD5 hash with a salt shorter than 8 characters is not detected:
  it is rejected and requires `htpasswd_encryption = md5`.

  Limit: a hash that is not marked this way can not be told from a plaintext
  password, the stored value is still accepted as the password of that user.
  This applies to traditional DES crypt (`htpasswd -d`), a bare hex digest and
  a hash behind any other prefix (like `!` or `*` of a locked account in
  `/etc/shadow`, or a quote character).

Default: `md5` _(< 3.3.0)_ / `autodetect` _(>= 3.3.0)_

##### htpasswd_cache

_(>= 3.4.0)_

Enable caching of htpasswd file based on size and mtime_ns

Default: `False`

##### delay

Average delay (in seconds) after failed or missing login attempts or denied access.

Default: `1`

##### failed_auth_delay_min

Minimum to which the execution time of failed authentication attempts will be padded.
This is the value at which failed-authentication execution-time padding will start
when a server process is started. If subsequent failed authentication attempts take
longer, the value will be adjusted upwards.

The main purpose of `failed_auth_delay_min` and `failed_auth_delay_max` is to impede
user-enumeration timing attacks. To achieve this, the timing distributions between
failed authentications resulting from an existing user with a failed password
verification and failed authentications resulting from a rejection due to a non-existing
user should be identical.

Depending on backend implementation and deployment, the latter may be much faster than
the former, allowing an attacker to ascertain whether a failed authentication is due to
a non-existing user or a wrongly guessed password. While the only way to achieve equal
response time distributions realiably across different server loads and latencies is an
equal-work approach, padding authentication time to a target corresponding to the longest
duration of a failed password verification can give some practical protection.

To cover a range of deployments out-of-the-box, Radicale by default implements a
per-instance learning approach that sets the padding target to `failed_auth_delay_min`
and subsequently adjusts upwards if failed authentications take longer than the
current value (subject to `failed_auth_delay_max`). The defaults are chosen to balance
security and performance across a range of deployments.

Important: The defaults do not provide adequate protection for setups with slow backends,
especially against cold-start attacks and may cause unnecessarily high delays after
temporary backend delays. To avoid both issues, administrators employing padding should
measure the typical worst-case durations of backend password verifications under high load
 and set both `failed_auth_delay_min` and `failed_auth_delay_max` to that same value or
a slightly higher value if acceptable.

In deployments where the backend takes care of potential timing differences using an
equal-work approach, both values can be set to `0` to disable padding.

Default: `0.5`

##### failed_auth_delay_max

Maximum to which the execution time of failed authentication attempts will be padded.
For a detailed explanation see `failed_auth_delay_min`.

Default: `3.0`

##### failed_auth_delay_learn_from_outliers

Determines how the learning algorithm for execution time padding for failed
authentications should react to failed authentication attempts that take longer than
`failed_auth_delay_max`. If set to `True`, the padding target is set to the maximum
in such cases. If set to `False`, such cases do not increase the learned target.

Default: True

##### realm

Message displayed in the client when a password is needed.

Default: `Radicale - Password Required`

##### server_timeout

_(>= 3.9.4)_

Timeout (in seconds) for the auth types `ldap`, `imap` and `oauth2`: the
longest time to wait for the connection to the authentication server and for
each further piece of data from it. It is not a limit for the whole login,
which consists of several such waits, it does not end a connection to a
server that keeps sending data slowly, and it does not cover the name
resolution of the server. It is not related to `[server] timeout`, which is
for the connections of clients to Radicale.

With the `ldap3` module the value is rounded up to whole seconds once the
connection is established. With the `python-ldap` module the limit applies to
each LDAP operation; an answer that starts and then stalls, and a TLS
handshake of an `ldaps://` connection, may not be covered, depending on the
LDAP library it is built with.

A login that runs into the timeout is not a failed login but an error of the
authentication backend: the request is answered with `500`, and the error
`auth/login permanent error of backend` names the server, the step of the
login and `server_timeout`, e.g. `LDAP server ldap://... did not answer in
time during the bind of the user (server_timeout = 10.0)`. The warning
`Failed login attempt ... (ldap/error:perm:backend)` still follows it. With
`ldap3` the step is not named if the timeout occurs while a connection is
closed after its last step.

As the login was not completed, nothing is stored in the cache of failed
logins (`cache_logins`), so the next login with the same credentials asks the
server again, and the padding of failed logins (`failed_auth_delay_min`) is
neither applied nor raised. The answer is still delayed by `[auth] delay`
and by `[server] delay_on_error`, like any other `500` of a login.

Any other failure to reach the server is answered as before: `401`
for `imap` and `oauth2`; for `ldap` with `ldap3` `401` at the user search and
at StartTLS and bind of the user, `500` at the other steps; for `ldap` with
`python-ldap` `401` at the bind of the user, `500` before it. So with `ldap`
the answer depends on the step that is reached: a directory that only stalls
at the bind of the user answers `500` for an existing user and `401` for an
unknown one. A timeout of the operating system that ends the connection
before `server_timeout` has passed, or while `server_timeout` is `0`, is
reported like a timeout of `server_timeout`.

With `ldap3` the group search also fails the request when the connection is
lost, where it used to continue without the groups from that search.

Increase the value for a server that answers slowly. Values well below a
second are not useful: the server cannot answer in time and every login
fails. `0` disables the timeout: a server that accepts the connection and
never answers then blocks the request forever. Values above `600` are
refused.

Default: `30`

##### ldap_uri

_(>= 3.3.0)_

URI to the LDAP server.
Mandatory for auth type `ldap`.

Default: `ldap://localhost`

##### ldap_base

_(>= 3.3.0)_

Base DN of the LDAP server.
Mandatory for auth type `ldap`.

Default: (unset)

##### ldap_reader_dn

_(>= 3.3.0)_

DN of a LDAP user with read access users and - if defined - groups.
Mandatory for auth type `ldap`.

Default: (unset)

##### ldap_secret

_(>= 3.3.0)_

Password of `ldap_reader_dn`.
Mandatory for auth type `ldap` unless `ldap_secret_file` is given.

Default: (unset)

##### ldap_secret_file

_(>= 3.3.0)_

Path to the file containing the password of `ldap_reader_dn`.
Mandatory for auth type `ldap` unless `ldap_secret` is given.

Default: (unset)

##### ldap_filter

_(>= 3.3.0)_

Filter to search for the LDAP entry of the user to authenticate.
It must contain '{0}' as placeholder for the login name.

Default: `(cn={0})`

##### ldap_user_attribute

_(>= 3.4.0)_

LDAP attribute whose value shall be used as the username after successful authentication.

If set, you can use flexible logins in `ldap_filter` and still have consolidated usernames,
e.g. to allow users to login using mail addresses as an alternative to _cn_ and finally map
to _uid_, simply set (example):
```ini
ldap_filter = (&(objectClass=inetOrgPerson)(uidNumber>=1000)(|(cn={0})(*mail*={0})))
ldap_user_attribute = uid
```
Even for simple filter setups, it is recommended to set it in order to get usernames exactly
as they are stored in LDAP and to avoid inconsistencies in the upper-/lower-case spelling of the
login names.

The attribute used must contain exactly one value, and this value must uniquely identify the
DN of the user. If this is not the case, authentication of the users affected by such an
insecure LDAP configuration will fail.

Since 3.9.3, cached logins use the username returned by LDAP. In earlier versions, only backend
authentication would return the mapped username while cached authentications would use the cached
login name as provided by the client.

Default: (unset, in which case the login name is directly used as the username)

> [!CAUTION]
> Never define an attribute which is able to be changed by user, otherwise user can map itself to another user

##### ldap_security

_(>= 3.5.2)_

Use encryption on the LDAP connection.

One of
* `none`
* `tls`
* `starttls`

Default: `none`

##### ldap_ssl_verify_mode

_(>= 3.3.0)_

Certificate verification mode for tls and starttls.

One of
* `NONE`
* `OPTIONAL`
* `REQUIRED`.

Default: `REQUIRED`

##### ldap_ssl_ca_file

_(>= 3.3.0)_

Path to the CA file in PEM format which is used to certify the server certificate

Default: (unset)

##### ldap_groups_attribute

_(>= 3.4.0)_

LDAP attribute in the authenticated user's LDAP entry to read the group memberships from.

E.g. `memberOf` to get groups on Active Directory and alikes, `groupMembership` on Novell eDirectory, ...

If set, get the user's LDAP groups from the attribute given.

For DN-valued attributes, the value of the RDN is used to determine the group names.
The implementation also supports non-DN-valued attributes: their values are taken directly.

The user's group names can be used later to define rights.

Default: (unset)

Requires group lookup type set to `from_auth` _(>= 3.8.0)_

##### ldap_group_members_attribute

_(>= 3.5.6)_

Attribute in the group entries to read the group's members from.

E.g. `member` for groups with objectclass `groupOfNames`.

Using `ldap_group_members_attribute`, `ldap_group_base` and `ldap_group_filter` is an alternative
approach to getting the user's groups. Instead of reading them from `ldap_groups_attribute`
in the user's entry, an additional query is performed to search for those groups beneath `ldap_group_base`,
that have the user's DN in their `ldap_group_members_attribute` and additionally fulfil `ldap_group_filter`.

As with DN-valued `ldap_groups_attribute`, the value of the RDN is used to determine the group names.

Default: (unset)

##### ldap_group_base

_(>= 3.5.6)_

Base DN to search for groups.
Only necessary if `ldap_group_members_attribute` is set, and if the base DN for groups differs from `ldap_base`.

Default: (unset, in which case `ldap_base` is used as fallback)

##### ldap_group_filter

_(>= 3.5.6)_

Search filter to search for groups having the user DN found as member.
Only necessary `ldap_group_members_attribute` is set, and you want the groups returned to be restricted
instead of all groups the user's DN is in.

Default: (unset)

##### ldap_ignore_attribute_create_modify_timestamp

_(>= 3.5.1)_

Quirks for Authentik LDAP server, which violates the LDAP RFCs:
add modifyTimestamp and createTimestamp to the exclusion list of internal ldap3 client
so that these schema attributes are not checked.

Default: `False`

##### dovecot_connection_type

_(>= 3.4.1)_

Connection type for dovecot authentication.

One of:
* `AF_UNIX`
* `AF_INET`
* `AF_INET6`

Note: credentials are transmitted in cleartext

Default: `AF_UNIX`

##### dovecot_socket

_(>= 3.3.1)_

Path to the Dovecot client authentication socket (eg. /run/dovecot/auth-client on Fedora).
Radicale must have read & write access to the socket.

Default: `/var/run/dovecot/auth-client`

##### dovecot_host

_(>= 3.4.1)_

Host of dovecot socket exposed via network

Default: `localhost`

##### dovecot_port

_(>= 3.4.1)_

Port of dovecot socket exposed via network

Default: `12345`

##### remote_ip_source

_(>= 3.5.6)_

For authentication mechanisms that are made aware of the remote IP
(such as dovecot via the `rip=` auth protocol parameter), determine
the source to use. Currently, valid values are

`REMOTE_ADDR` (default)
: Use the REMOTE_ADDR environment variable that captures the remote
  address of the socket connection.

`X-Remote-Addr`
: Use the `X-Remote-Addr` HTTP header value.

In the case of `X-Remote-Addr`, Radicale must be running be running
behind a proxy that you control and that sets/overwrites the
`X-Remote-Addr` header (doesn't pass it) so that the value passed
to dovecot is reliable. For example, for nginx, add

```
    proxy_set_header  X-Remote-Addr $remote_addr;
```

to the configuration sample.

Default: `REMOTE_ADDR`

##### imap_host

_(>= 3.4.1)_

IMAP server hostname.

One of:
* address
* address:port
* [address]:port	(for IPv5 addresses)
* imap.server.tld

Default: `localhost`

##### imap_security

_(>= 3.4.1)_

Secure the IMAP connection:

One of:
* `tls`
* `starttls`
* `none`

Default: `tls`

##### imap_append_domain

_(>= 3.7.6)_

Append `@` + domain to login before trying IMAP connection

Default: (unset)

##### oauth2_token_endpoint

_(>= 3.5.0)_

Endpoint URL for the OAuth2 token

Default: (unset)

##### oauth2_client_id

_(>= 3.7.0)_

Client ID used to request the Auth2 token

Default: `radicale`

##### oauth2_client_secret

_(>= 3.7.0)_

Client secret used to request the Auth2 token

Default: (unset)

##### pam_service

_(>= 3.5.0)_

PAM service name

Default: `radicale`

##### pam_group_membership

_(>= 3.5.0)_

PAM group user should be member of

Default: (unset)

##### lc_username

Сonvert username to lowercase.
Recommended to be `True` for case-insensitive auth providers like ldap, kerberos, ...

Default: `False`

Notes:
* `lc_username` and `uc_username` are mutually exclusive
* for auth type `ldap` the use of `ldap_user_attribute` is preferred over `lc_username`

##### uc_username

_(>= 3.3.2)_

Сonvert username to uppercase.
Recommended to be `True` for case-insensitive auth providers like ldap, kerberos, ...

Default: `False`

Notes:
* `uc_username` and `lc_username` are mutually exclusive
* for auth type `ldap` the use of `ldap_user_attribute` is preferred over `uc_username`

##### strip_domain

_(>= 3.2.3)_

Strip domain from username

Default: `False`

##### urldecode_username

_(>= 3.5.3)_

URL-decode the username.
If the username is an email address, some clients send the username URL-encoded
(notably iOS devices) breaking the authentication process
(user@example.com becomes user%40example.com).
This setting forces decoding the username.

Default: `False`

#### [group]

_(>= 3.8.0)_

User's group membership also give you access to group collections, if those exist.
* Group collections are placed directly under *collection_root_folder*`/GROUPS/`
  with the base64-encoded group name as the collection folder name.
* Group collections folders are not created automatically.
  This must be done manually. In the [LDAP-authentication section of Radicale's wiki](https://github.com/Kozea/Radicale/wiki/LDAP-authentication) you can find a script to create a group calendar.

##### type

The method to lookup groups for username

Available types are:

* `none`
  No groups lookup at all

* `from_auth`
  Group lookup by authentication type (if supported)

* `htgroup`
  Use an
  [Apache htgroup file](https://httpd.apache.org/docs/2.4/mod/mod_authz_groupfile.html)
  to store groups and their members

Default: `none`

##### htgroup_filename

_(>= 3.8.0)_

Path to the htgroup file.

Members are matched against the user name after authentication, i.e. after
`lc_username`, `uc_username`, `urldecode_username` and `strip_domain` and after
any renaming by the authentication backend (e.g. `ldap_user_attribute`), not
against the login as sent by the client.
Members are separated by spaces, so a user name that contains a space cannot
be a member of a group.

Default: `/etc/radicale/groups`

##### htgroup_cache

_(>= 3.8.0)_

Enable caching of htgroup file based on size and mtime_ns

Default: `False`

##### group_collections_folder

_(>= 3.8.0)_

Folder under *collection_root_folder* containing collections of base64 encoded group names _(>= 3.3.0)_

Default: `GROUPS`

Unset if not required or unwanted

Note: only supported on case-sensitive file systems

#### [rights]

##### type

Authorization backend that is used to check the access rights to collections.

The default and recommended backend is `owner_only`. If access to calendars
and address books outside the user's collection directory (that's `/username/`)
is granted, clients will not detect these collections automatically and
will not show them to the users.
Choosing any other authorization backend is only useful if you access
calendars and address books directly via URL.

Available backends are:

* `authenticated`  
  Authenticated users can read and write everything.

* `owner_only`  
  Authenticated users can read and write their own collections under the path
  */USERNAME/*.

* `owner_write`  
  Authenticated users can read everything and write their own collections under
  the path */USERNAME/*.

* `from_file`  
  Load the rules from a file.

Default: `owner_only`

##### file

Name of the file containing the authorization rules for the `from_file` backend.
See the [Rights](#authorization-and-rights) section for details.

Default: `/etc/radicale/rights`

##### permit_delete_collection

_(>= 3.1.9)_

Global permission to delete complete collections. Moving or renaming a
collection (`MOVE`) is treated as a delete.
* If `False` it can be explicitly granted per collection by *rights* permissions: `D`
* If `True` it can be explicitly forbidden per collection by *rights* permissions: `d`

Default: `True`

##### permit_overwrite_collection

_(>= 3.3.0)_

Global permission to overwrite complete collections.
* If `False` it can be explicitly granted per collection by *rights* permissions: `O`
* If `True` it can be explicitly forbidden per collection by *rights* permissions: `o`

Default: `True`

#### [storage]

##### type

Backend used to store data.

Available backends are:

* `multifilesystem`  
  Stores the data in the filesystem.

* `multifilesystem_nolock`  
  The `multifilesystem` backend without file-based locking.
  Must only be used with a single process.

Default: `multifilesystem`

##### filesystem_folder

Folder for storing local collections; will be auto-created if not present.

Default: `/var/lib/radicale/collections`

##### filesystem_cache_folder

_(>= 3.3.2)_

Folder for storing cache of local collections; will be auto-created if not present

Default: (filesystem_folder)

Note: only used if use_cache_subfolder_* options are active

Note: can be used on multi-instance setup to cache files on local node (see below)

##### use_cache_subfolder_for_item

_(>= 3.3.2)_

Use subfolder `collection-cache` for cache file structure of 'item' instead of inside collection folders, created if not present

Default: `False`

Note: can be used on multi-instance setup to cache 'item' on local node

##### use_cache_subfolder_for_history

_(>= 3.3.2)_

Use subfolder `collection-cache` for cache file structure of 'history' instead of inside collection folders, created if not present

Default: `False`

Note: only use on single-instance setup: it will break consistency with clients in multi-instance setup

##### use_cache_subfolder_for_synctoken

_(>= 3.3.2)_

Use subfolder `collection-cache` for cache file structure of 'sync-token' instead of inside collection folders, created if not present

Default: `False`

Note: only use on single-instance setup: it will break consistency with clients in multi-instance setup

##### use_mtime_and_size_for_item_cache

_(>= 3.3.2)_

Use last modification time (in nanoseconds) and size (in bytes) for 'item' cache instead of SHA256 (improves speed)

Default: `False`

Notes:
* check used filesystem mtime precision before enabling
* conversion is done on access
* bulk conversion can be done offline using the storage verification option `radicale --verify-storage`

##### cache_sync_token

_(>= 3.9.5)_

Remember the sync token of a collection instead of deriving it on every request (improves speed)

Deriving it walks every item of the collection, with a file operation or two per item, and a client asks for the token on every page load - a webmail that lists the calendars of an account asks four times at once.

Default: `False`

Notes:
* turn it on only after checking the mtime precision of the used filesystem
* the remembered token is dropped by every write
* a change made behind Radicale's back is noticed through the modification time of the collection folder, so the cache is only used when that time is kept apart finely enough; this is measured at startup, and the cache is turned off when it is not

##### filesystem_fsync

Sync file system after each write

Default: `True`

##### folder_umask

_(>= 3.3.2)_

umask to use for folder creation (not applicable for OS Windows)

Default: (system-default, usually `0022`)

Useful values:
* `0077` (user:rw group:- other:-)
* `0027` (user:rw group:r other:-)
* `0007` (user:rw group:rw other:-)
* `0022` (user:rw group:r other:r)

##### max_sync_token_age

Delete sync-tokens that are older than the specified time (in seconds).

Default: `2592000`

##### skip_broken_item

_(>= 3.2.2)_

Skip broken item instead of triggering an exception

Default: `True`

##### strict_preconditions

_(>= 3.5.8)_

Strict preconditions check on PUT in case item already exists [RFC6352#9.2](https://www.rfc-editor.org/rfc/rfc6352#section-9.2)

Default: `False`

##### hook

Command that is run after changes to storage. See the
[Versioning collections with Git](#versioning-collections-with-git)
tutorial for an example.

Default: (unset)

Supported placeholders:
 - `%(user)s`: logged-in (or in case of sharing: mapped) user
 - `%(cwd)s`: current working directory _(>= 3.5.1)_
 - `%(path)s`: full path of item _(>= 3.5.1)_
 - `%(to_path)s`: full path of destination item (only set on MOVE request) _(>= 3.5.5)_
 - `%(request)s`: request method _(>= 3.5.5)_
 - `%(actor)s`: logged-in user _(>= 3.9.0)_

The command will be executed with base directory defined in `filesystem_folder` (see above)

##### predefined_collections

Create predefined user collections.

Example:
```json
{
  "def-addressbook": {
     "D:displayname": "Personal Address Book",
     "tag": "VADDRESSBOOK"
  },
  "def-calendar": {
     "C:supported-calendar-component-set": "VEVENT,VJOURNAL,VTODO",
     "D:displayname": "Personal Calendar",
     "tag": "VCALENDAR"
  }
}
```
Default: (unset)

#### [web]

##### type

The backend that provides the web interface of Radicale.

Available backends are:

* `none`  
  Simply shows the message "Radicale works!".

* `internal`  
  Allows creation and management of address books and calendars.

Default: `internal`

##### prefer_browser_login

_(>= 3.7.4)_

Includes browser credentials in the web UI's initial authentication probe, skipping
the login page if the server accepts them. Useful when authentication involves
redirects (e.g. OIDC) or header-based auth set by a reverse proxy.

Default: `False`

#### [logging]

##### level

Set the logging level.

Available levels are:
* `trace` _(>= 3.7.1)_
* `debug`
* `info`
* `notice` _(>= 3.7.1)_
* `warning`
* `error`
* `critical`
* `alert` _(>= 3.7.1)_

Default: `warning` _(< 3.2.0)_ / `info` _(>= 3.2.0)_

##### limit_content

_(>= 3.7.0)_

Limit content of wrapped text (chars)

Default: `3000`

##### trace_on_debug

_(> 3.5.4)_ && _(< 3.7.1)_

Do not filter debug messages starting with 'TRACE'

Default: `False`

##### trace_filter

_(> 3.5.4)_ && _(< 3.7.1)_

Filter debug messages starting with 'TRACE/<TOKEN>'

Prerequisite: `trace_on_debug = True`

_(>= 3.7.1)_

Filter trace messages starting with '<TOKEN>'

Prerequisite: `level = trace`

Default: (empty)

##### mask_passwords

Do not include passwords in logs.

Default: `True`

##### bad_put_request_content

_(>= 3.2.1)_

Log bad PUT request content (for further diagnostics)

Default: `False`

##### backtrace_on_debug

_(>= 3.2.2)_

Log backtrace on `level = debug`

Default: `False`

##### request_header_on_debug

_(>= 3.2.2)_

Log request header on `level = debug`

Default: `False`

##### request_content_on_debug

_(>= 3.2.2)_

Log request content (body) on `level = debug`

Default: `False`

##### response_header_on_debug

_(>= 3.5.10)_

Log response header on `level = debug`

Default: `False`

##### response_content_on_debug

_(>= 3.2.2)_

Log response content (body) on `level = debug`

Default: `False`

##### request_header_on_notice_condition

_(>= 3.7.3)_

Log request header on `level = notice` if condition is fulfilled

Default: `{}`

Format: JSON structure as text

Supported tokens:
  * `method`
  * `path`
  * `useragent`
  * `host` (IPv4/IPv6 address/network)
  * `login`
  * `status` (only supported on responses)

Supported matches:
  * str: `startswith`, `endswith`, `equal`, `re`
  * int: `==`, `<`, `<=`, `>=`, `>`, `!=`
  * IP address: `equal`, `==`, `!=`
  * IP network: `included`, `excluded`

Examples:
  * `{"method": {"match": "equal", "value": "GET"}, "login": {"match": "equal", "value": "owner"}}`
  * `{"method": {"match": "equal", "value": "PUT"}, "status": {"match": ">=", "value": "201"}, "host": {"match": "included", "value": "127.0.0.0/8"}}`
  * `{"method": {"match": "equal", "value": "PUT"}, "path": {"match": "re", "value": "ev?nt[01]"}}`

##### request_content_on_notice_condition

_(>= 3.7.3)_

Log request content (body) on `level = notice` if condition is fulfilled

Default: `{}`

Format: see `request_header_on_notice_condition`

##### response_header_on_notice_condition

_(>= 3.7.3)_

Log response header on `level = notice` if condition is fulfilled

Default: `{}`

Format: see `request_header_on_notice_condition`

##### response_content_on_notice_condition

_(>= 3.7.3)_

Log response content (body) on `level = notice` if condition is fulfilled

Default: `{}`

Format: see `request_header_on_notice_condition`

##### rights_rule_doesnt_match_on_debug

_(>= 3.2.3)_

Log rights rule which doesn't match on `level = debug`

Default: `False`

##### storage_cache_actions_on_debug

_(>= 3.3.2)_

Log storage cache actions on `level = debug`

Default: `False`

##### profiling

_(>= 3.5.10)_

Log profiling data on level=info

Default: `none`

One of
* `none` (disabled)
* `per_request` (above minimum duration)
* `per_request_method` (regular interval)

##### profiling_per_request_min_duration

_(>= 3.5.10)_

Log profiling data per request minimum duration (seconds) before logging, otherwise skip

Default: `3`

##### profiling_per_request_header

_(>= 3.5.10)_

Log profiling request header (if passing minimum duration)

Default: `False`

##### profiling_per_request_xml

_(>= 3.5.10)_

Log profiling request XML (if passing minimum duration)

Default: `False`

##### profiling_per_request_method_interval

_(>= 3.5.10)_

Log profiling data per method interval (seconds)
Triggered by request, not active on idle systems

Default: `600`

##### profiling_top_x_functions

_(>= 3.5.10)_

Log profiling top X functions (limit)

Default: `10`

#### [headers]

This section can be used to specify additional HTTP headers that will be sent to clients.

An example to relax the same-origin policy:

```ini
Access-Control-Allow-Origin = *
```

An example to set CSP to disallow execution of unknown javascript:

```ini
Content-Security-Policy = default-src 'self'; object-src 'none'
```


#### [hook]

##### type

Hook binding for event changes and deletion notifications.

Available types are:

* `none`  
  Disabled. Nothing will be notified.

* `rabbitmq` _(>= 3.2.0)_  
  Push the message to the rabbitmq server.

  The installation of Python's **pika** module is required for this to work
  (`pip install radicale[rabbitmq]`, or an OS-wide installation of the
  distribution package, e.g. `python3-pika`).

* `email` _(>= 3.5.5)_  
  Send an email notification to event attendees. Unless `[auth] type` is
  `none`, nothing is sent if the person who makes the change is not signed in,
  e.g. with a writable share link. Emails are still sent if somebody who is
  signed in changes or deletes such an event later.

  With several server processes (e.g. Gunicorn with `--workers 8`), the emails
  for two quick changes of an event can be sent in the wrong order.

Default: `none`

##### dryrun

_(> 3.5.4)_

Dry-Run / simulate (i.e. do not really trigger) the hook action.

Default: `False`

##### rabbitmq_endpoint

_(>= 3.2.0)_

End-point address for rabbitmq server.
E.g.: `amqp://user:password@localhost:5672/`

Default: (unset)

##### rabbitmq_topic

_(>= 3.2.0)_

RabbitMQ topic to publish message in.

Default: (unset)

##### rabbitmq_queue_type

_(>= 3.2.0)_

RabbitMQ queue type for the topic.

Default: (unset)

##### smtp_server

_(>= 3.5.5)_

Address of SMTP server to connect to.

If the server cannot be reached or does not answer within 60 seconds, an error
is logged, and no more emails are sent for that request.

Default: (unset)

##### smtp_port

_(>= 3.5.5)_

Port on SMTP server to connect to.

Default: `25`

##### smtp_security

_(>= 3.5.5)_

Use encryption on the SMTP connection.

One of:
* `none`
* `tls`
* `starttls`

Default: `none`

##### smtp_ssl_verify_mode

_(>= 3.5.5)_

The certificate verification mode for tls and starttls.

One of:
* `NONE`
* `OPTIONAL`
* `REQUIRED`

Default: `REQUIRED`

##### smtp_username

_(>= 3.5.5)_

Username to authenticate with SMTP server.
Leave empty to disable authentication (e.g. using local mail server).

Default: (unset)

##### smtp_password

_(>= 3.5.5)_

Password to authenticate with SMTP server.
Leave empty to disable authentication (e.g. using local mail server).
Prefer `smtp_password_file` when deploying with a secrets manager.

Default: (unset)

##### smtp_password_file

_(>= 3.8.0)_

Path of a file containing the SMTP server password (for example `/run/secrets/smtp_password`).
When set, the file contents are used instead of `smtp_password` (trailing newlines are stripped).

Default: (unset)

##### from_email

_(>= 3.5.5)_

Email address to use as sender in email notifications.

Default: (unset)

##### mass_email

_(>= 3.5.5)_

When enabled, send one email to all attendee email addresses.
When disabled, send one email per attendee email address.

Default: `False`

##### itip_enabled

Enable optional iTIP (RFC 5546) scheduling messages sent by email using iMIP
(RFC 6047). With this setting enabled, the email hook sends individual
`REQUEST` and `CANCEL` messages instead of legacy event notifications.
Each outgoing calendar message contains only the recipient's attendee entry,
and none of the organizer's reminders (`VALARM`).

New events send invitations to eligible attendees. Adding an attendee sends
an invitation only to the new attendee when other event details are unchanged.
Removing an attendee sends a cancellation to the removed attendee; changing
event details sends updates to existing attendees; deleting an event sends
cancellations. Saving an event without changes does not send another message.
Attendees with `SCHEDULE-AGENT=CLIENT` or `SCHEDULE-AGENT=NONE` do not receive
server-generated messages.

Requires the email hook (`type = email`), SMTP configuration, and a non-empty
`itip_owner_map` or `itip_organizer_is_username = True`. This setting cannot
be used with `mass_email = True`.

Only resources containing a single `VEVENT` are supported, including recurring
masters using `RRULE`. Recurrence overrides with multiple `VEVENT` components
are not supported. This is not a complete CalDAV scheduling implementation:
incoming attendee replies and RFC 6638 inbox/outbox handling are not provided.
SMTP delivery is best-effort, without a persistent queue or retries; an
unchanged resave will not retry an email lost to a delivery failure.

Default: `False`

##### itip_owner_map

Ordered mapping from authenticated Radicale username regular expressions to
organizer email address templates, used to authorize outgoing iTIP messages.
Supply a valid JSON object, for example:

```ini
itip_owner_map = {"alice": "alice@example.com", "bob": "bob@example.com"}
```

Patterns are matched against the **whole** username (implicit
`^` and `$`, including for alternatives). The first matching rule wins; place
specific rules before catch-all rules. Replacements use `{1}`, `{2}`, etc. for
capture groups and `{0}` for the whole username, not backslash references.
Double braces (`{{` and `}}`) represent literal braces in replacement strings.
Invalid regexes or replacement references are configuration errors. An expanded
value that is not a single email address grants no mapped identity and supplies
no Reply-To. The same rules supply ownership, principal addresses, and, when
enabled, `itip_owner_reply_to`.

Case matters, as `alice` and `Alice` are two users (before 3.9.5, it was
ignored). With `lc_username`, write the names in the patterns in lower case. A
pattern that starts with `(?i)` ignores case, but also matches look-alikes such
as `alıce`. Do not use that if people can choose their usernames.

Examples when the authenticated username still contains its domain:

```ini
# Pass all email usernames through
itip_owner_map = {"(.+)@(.+)": "{1}@{2}"}
# Or allow only selected users
itip_owner_map = {"(user1|user2|user3)@(.+)": "{1}@{2}"}
# Or restrict selected users to one domain (JSON requires doubled backslashes)
itip_owner_map = {"(user3|user4)@(otherdomain\\.example)": "{1}@{2}"}
```

When `auth.strip_domain = True`, or usernames have no domain, append one:

```ini
# All users in one domain
itip_owner_map = {"(.+)": "{1}@domain.example"}
# Or selected users in different domains
itip_owner_map = {"(user1|user2)": "{1}@domain.example", "(user3|user4)": "{1}@otherdomain.example"}
```

Mapping runs after authentication's username normalization; it cannot recover a
stripped domain. Broad rules authorize every matching authenticated user, so use
an allowlist if only selected users should send scheduling messages.

Broad rules can also give two users the same address. With
`{"alice": "a.smith@example.com", "(.+)": "{1}@example.com"}`, a user `a.smith`
owns Alice's address too, and `bob` and `Bob` own the same one. Do not use such
rules if people can choose their usernames.

**Migration:** Plain keys such as `alice` still work. All keys are now regexes:
escape metacharacters in existing literal usernames, especially dots in email
addresses (for example, `"alice@example\\.com"` in JSON). Do not lowercase
regex syntax: escapes such as `\S` retain their usual Python regex meaning.

This setting is required when `itip_enabled = True`, unless
`itip_organizer_is_username = True`. A scheduling message is
sent only when the event's `ORGANIZER` email matches the authenticated user's
mapped address (case-insensitively). Unmapped users and organizer mismatches
send no scheduling messages. The SMTP `from_email` setting does not establish
organizer ownership. The user's own principal lists the mapped address
first in `calendar-user-address-set` (RFC 6638), so CalDAV clients can set
it as `ORGANIZER`.

Default: `{}`

##### itip_owner_reply_to

_(>= 3.9.2)_

When enabled, add a `Reply-To` header to outgoing iTIP invitations, updates, and
cancellations using the authenticated actor's explicit entry in
`itip_owner_map`. This option is relevant when `type = email` and
`itip_enabled = True`.

For example, with the following configuration:

```ini
[hook]
type = email
from_email = calendar@example.com
itip_enabled = True
itip_owner_map = {"alice": "alice@example.com", "bob": "bob@example.com"}
itip_owner_reply_to = True
```

Alice's authorized scheduling notifications use `calendar@example.com` as the
MIME `From` and SMTP envelope sender, and `alice@example.com` as `Reply-To`.
SMTP server configuration and any required credentials are still needed; this
snippet illustrates Reply-To behavior, not a complete mail-server setup.

The default is `False`, so existing behavior is unchanged unless explicitly
enabled. If the authenticated actor has no explicit map entry, no `Reply-To`
is added and ordinary email replies use the global `from_email` address. The
`itip_organizer_is_username` option may authorize scheduling for an email
username, but does not provide a Reply-To address. This routes ordinary email
replies only; it does not process calendar RSVP replies or add scheduling
inboxes/outboxes or delegated-calendar ownership discovery. Legacy email
notifications are unchanged.

Default: `False`

##### itip_organizer_is_username

_(>= 3.9.1)_

When enabled, an authenticated user whose username is an email address
(one `@`, non-empty local part and domain, no whitespace) owns that address
as `ORGANIZER`, compared case-insensitively, without an `itip_owner_map`
entry. A username that is not an email address gets nothing from this
setting. It can be combined with `itip_owner_map`: a user then owns both the
mapped address and the username address. With this setting enabled,
`itip_owner_map` may be empty. The user's own principal then also lists
`mailto:<username>` in `calendar-user-address-set` (RFC 6638), after a mapped
address, so CalDAV clients can set it as `ORGANIZER`.

Only enable it when usernames are email addresses that users cannot choose
freely, for example behind a single sign-on reverse proxy
(`http_x_remote_user`) whose identity provider vouches for the email, or with
LDAP using the mail attribute as login. Accounts created by an administrator
(e.g. `htpasswd`) are fine too. Where someone can pick their own username,
a username that looks like another person's email address would let them
send invitations and cancellations as that address.

Default: `False`

##### new_or_added_to_event_subject

_(>= 3.9.5)_

Template to use for the subject of the email sent to an attendee when the event is created or they are added to a pre-existing event.

The same placeholders as for `new_or_added_to_event_template` will be replaced.

Providing any words prefixed with $ not included in that placeholder list will result in an error.

Default: `You have been added to an event`

##### itip_outbox

_(>= 3.9.5)_

When enabled, serve a pragmatic subset of the RFC 6638 schedule
outbox: the user's own principal reports
`CALDAV:schedule-outbox-URL` pointing to `/.outbox/<user>/`, and a
`POST` of an iTIP message to that URL is processed. This closes the
return path of `itip_enabled` scheduling: when an attendee replies,
the reply's `PARTSTAT` is applied to the organizer's copy of the
event.

This first step is deliberately small:

* Only `METHOD:REPLY` messages with exactly one plain `VEVENT` (no
  `RECURRENCE-ID` override) are accepted; anything else gets `400` and
  changes nothing.
* The `Content-Type` must be `text/calendar`; any other gets `400`.
  Otherwise, another website could answer in the name of a user whose
  browser is signed in.
* The `POST` must be authenticated as the owner of the outbox (anonymous
  gets `401`, another user's outbox `403`). The poster must own at least one
  iTIP address through `itip_owner_map` or `itip_organizer_is_username`, and
  must not be a user the `[rights]` file denies entirely (the poster needs
  some access to its own principal). No rights on the organizer's calendar
  are required: an attendee answers an invitation without being able to read
  the organizer's calendar; what stays small is the write itself, limited to
  the poster's own `PARTSTAT`.
* If one address is mapped to several users in `itip_owner_map`, replies for
  that organizer are refused (`403`) rather than applied to an arbitrary one
  of them: disambiguate the map instead. The ambiguity counts users whose
  principal exists on the server, so a reply can work today and start to be
  refused once the second mapped user first connects.
* Only `ATTENDEE` lines whose address the poster owns are applied; what the
  message says about attendees the poster is not is ignored. The only field
  the outbox decides to change is the `PARTSTAT` parameter of those attendee
  lines (`NEEDS-ACTION`, `ACCEPTED`, `DECLINED`, `TENTATIVE`, `DELEGATED`);
  as with every `PUT`, the stored object is re-serialized, so unrelated
  formatting (line folding, parameter order) can still normalize.
* The accounts in `itip_outbox_relay_users` are an exception: they need no
  iTIP address, and may answer for another attendee.
* The `ORGANIZER` address must belong to a local principal. Replies for
  organizers on other servers are refused (`404`), never relayed, so no SMTP
  is involved.
* That principal must also organize the stored event. A reply to an event they
  only attend is refused (`404`).
* The write takes the organizer's storage lock and goes through the normal
  item-upload path, so ETags, sync tokens, webhooks and the `[storage] hook`
  behave as for a `PUT`. The email hook sends nothing for a `PARTSTAT`-only
  change, because that is not an event update in its diff.

Out of scope here: a schedule inbox that stores messages,
`METHOD:REQUEST` auto-accept, off-server relaying, per-instance
(override) replies, `SCHEDULE-STATUS` parameters on the updated
`ATTENDEE` lines, and forwarding the status change to the event's
other attendees. The OPTIONS `DAV:` header does not advertise
`calendar-auto-schedule` (RFC 6638 section 2), because that token
claims the full feature, inbox included.

Deviations from RFC 6638, so nobody is surprised:

* The transport is not the RFC's. RFC 6638 has no normative
  "attendee's client POSTs a REPLY to its own outbox" flow for CalDAV
  clients (an attendee normally updates their own copy, section B.3,
  and the server delivers to the organizer's inbox; a strict
  interpretation of the `CALDAV:valid-organizer` POST precondition,
  section 5.2.2, would even reject this message shape). On a
  single-server instance, accepting the reply at the poster's outbox
  and applying it directly collapses outbox, inbox and processing
  into one step: same end state, simpler mechanism.
* The outbox is a processing endpoint, not a discoverable resource:
  `/.outbox/<user>/` does not answer `PROPFIND` with
  `CALDAV:schedule-outbox` in `DAV:resourcetype` and reports no
  `schedule-send` privileges (RFC 6638 sections 2.1 and 6.2). A
  client that validates the resource before posting may refuse to
  use it; only the reply-application path described here works, and
  everything else fails closed.
* A successful `POST` answers `204` with an empty body, not the
  `201` plus `cal:schedule-response` body of the RFC examples.
* The `MUST` to set `SCHEDULE-STATUS` on the updated attendees and
  the `SHOULD` to forward the change to other attendees (section
  4.2) are not implemented (see the list above).

With `rights` type `from_file` in a sharing-token or path-mapped
layout, principal paths and configured usernames may not line up;
the outbox then finds no organizer and refuses the reply (it fails
closed, never writes to the wrong calendar).

For example, with two users of the same server:

```ini
[hook]
type = email
itip_enabled = True
itip_owner_map = {"alice": "alice@example.com", "bob": "bob@example.com"}
itip_outbox = True
```

When Alice invites Bob (whose `mailto` is `bob@example.com`) and Bob's client
posts the resulting reply to `/.outbox/bob/`, Alice's copy of the event shows
Bob as `ACCEPTED`. Guests outside the server keep answering by email (iMIP);
this outbox neither replaces nor blocks that path. See
`itip_outbox_relay_users` for a way to record those replies.

Default: `False`

##### itip_outbox_relay_users

_(>= 3.9.5)_

Comma-separated usernames that may post a reply to their own outbox on behalf
of any attendee. Requires `itip_outbox`.

This is for replies that arrive by email, which Radicale does not receive. A
separate program reads the mailbox and posts the replies to the outbox of its
own account, which no person should use. Radicale emails invitations to its
own users too, so the program can also record their replies.

Such an account can only change the `PARTSTAT` of somebody who is already on
the event, and needs no rights on the organizer's calendar. It can do that for
every event organized by a local user with an iTIP address, though, and
Radicale cannot tell who sent an email. The program must therefore:

* only use a `METHOD:REPLY` with one `VEVENT`, one `ATTENDEE` line and no
  `RECURRENCE-ID`. An answer to one occurrence would otherwise count for the
  whole series.
* check that the `From` address is the `mailto:` address of the `ATTENDEE`
  line, and that the `dmarc` result in the `Authentication-Results` header is
  `pass` for the domain of that address. Only trust a header added by your own
  mail server, and do not just search it for `dmarc=pass`: a sender can add a
  fake header, or have that text in an address of their own.
* skip a reply whose `ORGANIZER` is not the owner of the mailbox. Some mail
  systems leave the `ORGANIZER` out, so the program has to add it then.
* skip a reply that is older than the last one of the same attendee for the
  same event (compare `SEQUENCE`, then `DTSTAMP`). Radicale applies replies in
  the order in which they are posted.
* not post the text it received, but a new reply that an iCalendar library
  makes from the `UID`, the `ORGANIZER`, the checked address and one of the
  `PARTSTAT` values listed at `itip_outbox`.

A reply gets `403` if it has more than one `ATTENDEE` line, or if the value of
that line is not just a `mailto:` address. RFC 5546 section 3.2.3 allows only
the attendee who replies, and a guest could otherwise answer for another guest.
A delegation only sets the status to `DELEGATED`: the substitute is not added
to the event, and a reply that also lists the substitute gets `403`.

For example, with a program that signs in as `mailbot`:

```ini
[hook]
type = email
itip_enabled = True
itip_owner_map = {"alice": "alice@example.com"}
itip_owner_reply_to = True
itip_outbox = True
itip_outbox_relay_users = mailbot
```

With `itip_owner_reply_to`, the guests answer to Alice's address. The program
reads her mailbox and posts the replies to `/.outbox/mailbot/`.

Default: (empty)

##### new_or_added_to_event_template

_(>= 3.5.5)_

Template to use for added/updated event email body sent to an attendee when the event is created or they are added to a pre-existing event.

The following placeholders will be replaced:
* `$organizer_name`: Name of the organizer, or "Unknown Organizer" if not set in event
* `$from_email`: Email address the email is sent from
* `$attendee_name`: Name of the attendee (email recipient), or "everyone" if mass email enabled.
* `$event_title`: Name/summary of the event, or "No Title" if not set in event
* `$event_start_time`: Start time of the event in ISO 8601 format
* `$event_end_time`: End time of the event in ISO 8601 format, or "No End Time" if the event has no end time
* `$event_location`: Location of the event, or "No Location Specified" if not set in event

Providing any words prefixed with $ not included in the list above will result in an error.

Default: 
```
Hello $attendee_name,

You have been added as an attendee to the following calendar event.

    $event_title
    $event_start_time - $event_end_time
    $event_location

This is an automated message. Please do not reply.
```

##### deleted_or_removed_from_event_subject

_(>= 3.9.5)_

Template to use for the subject of the email sent to an attendee when the event is deleted or they are removed from the event.

The same placeholders as for `deleted_or_removed_from_event_template` will be replaced.

Providing any words prefixed with $ not included in that placeholder list will result in an error.

Default: `An event you were invited to has been deleted`

##### deleted_or_removed_from_event_template

_(>= 3.5.5)_

Template to use for deleted/removed event email body sent to an attendee when the event is deleted or they are removed from the event.

The following placeholders will be replaced:
* `$organizer_name`: Name of the organizer, or "Unknown Organizer" if not set in event
* `$from_email`: Email address the email is sent from
* `$attendee_name`: Name of the attendee (email recipient), or "everyone" if mass email enabled.
* `$event_title`: Name/summary of the event, or "No Title" if not set in event
* `$event_start_time`: Start time of the event in ISO 8601 format
* `$event_end_time`: End time of the event in ISO 8601 format, or "No End Time" if the event has no end time
* `$event_location`: Location of the event, or "No Location Specified" if not set in event

Providing any words prefixed with $ not included in the list above will result in an error.

Default:
```
Hello $attendee_name,

The following event has been deleted.

    $event_title
    $event_start_time - $event_end_time
    $event_location

This is an automated message. Please do not reply.
```

##### updated_event_subject

_(>= 3.9.5)_

Template to use for the subject of the email sent to an attendee when non-attendee-related details of the event are updated.

The same placeholders as for `updated_event_template` will be replaced.

Providing any words prefixed with $ not included in that placeholder list will result in an error.

Default: `An event you are invited to has been updated`

##### updated_event_template

_(>= 3.5.5)_

Template to use for updated event email body sent to an attendee when non-attendee-related details of the event are updated.

Existing attendees will NOT be notified of a modified event if the only changes are adding/removing other attendees.

The following placeholders will be replaced:
* `$organizer_name`: Name of the organizer, or "Unknown Organizer" if not set in event
* `$from_email`: Email address the email is sent from
* `$attendee_name`: Name of the attendee (email recipient), or "everyone" if mass email enabled.
* `$event_title`: Name/summary of the event, or "No Title" if not set in event
* `$event_start_time`: Start time of the event in ISO 8601 format
* `$event_end_time`: End time of the event in ISO 8601 format, or "No End Time" if the event has no end time
* `$event_location`: Location of the event, or "No Location Specified" if not set in event

Providing any words prefixed with $ not included in the list above will result in an error.

Default:
```
Hello $attendee_name,
            
The following event has been updated.

    $event_title
    $event_start_time - $event_end_time
    $event_location
    
This is an automated message. Please do not reply.
```

#### [push]

The options of WebDAV-Push (https://bitfire.at/webdav-push) support.
It needs the `pywebpush` and `py_vapid` libraries. Radicale depends on
them on Python 3.10 and later. On Python 3.9 they are not installed and
push stays off.

With push on, `OPTIONS` adds `webdav-push` to the `DAV` header for an
authenticated user with read access to the path. `PROPFIND` returns the
properties `P:transports` (the VAPID public key), `P:topic` and
`P:supported-triggers` (namespace `https://bitfire.at/webdav-push`) on
calendars, address books and principals, when asked for them by name or
with `propname`. The `OPTIONS` header is a hint based on the rights of
the path. The properties are authoritative and are withheld in addition
for anonymous, write-only, free-busy-only and token-shared access.

A client registers by sending a `POST` with a `P:push-register` body to a
calendar, an address book or a principal that it may read, with the same
rights as for the push properties above. The answer is `201` for a new
registration and `204` when the same user registers the same push URL
again on the same collection. It carries a `Location`
(the path `<base_prefix>/.push/<id>`) and an `Expires` date, which is the
requested date, or 30 days if there is none or the requested date is already
in the past, and never later than `max_lifetime` from now. A client removes its
registration with `DELETE` on that `Location` (`204`; `403` for another user's
registration; `404` if unknown or expired).
A user may hold 50 registrations and a collection may hold 50; registering
the same push URL again on the same collection still works at the limit,
because it replaces the old one. Expired registrations do not count. Over the
limit the request is refused with `P:invalid-subscription`.
Refusals are `403` with the precondition `P:invalid-subscription`,
`P:push-not-available` or `P:no-supported-trigger`. If the registrations
cannot be stored, or any other unexpected error happens while registering,
the answer is `P:push-not-available`; a failed removal is `500`. The cause
is logged.

The push resource of a registration is checked against server-side request
forgery: it must be an `https` URL without credentials, and its host must
resolve only to public addresses. Loopback, link-local (such as the cloud
metadata address `169.254.169.254`), private, unspecified, multicast and
reserved addresses are refused with `P:invalid-subscription`, unless
`allow_private_targets` is on. The check is repeated when a message is sent,
and the connection is refused when it reaches a non-public address.

A change made through `PUT`, `DELETE`, `PROPPATCH`, `MKCOL`, `MKCALENDAR`,
`MOVE` or a `POST` to the schedule outbox queues a message, for the triggers a registration asked for only. A
`PROPPATCH` of a share overlay changes no collection and sends nothing. Content
updates are always depth 1: a request for depth 0 is registered as 1.

A request header `Push-Dont-Notify` leaves registrations out of the message
for that request. `*` alone leaves all out. A list of registration URLs leaves
out those of the user's own registrations; the first 32 distinct well-formed
ids are read, and ids of other users count toward the 32. `*` mixed with URLs
is ignored, as is a quoted `"*"`. Another write to the same collection within
the merge delay still notifies.

Before a message is sent, the rights of the user who registered are checked
again, with the groups saved at registration. A user who lost the right gets no
message, and the registration stays. Only the rights are evaluated: the server
does not check that the user still exists or still belongs to the saved groups.
A user who was removed or disabled, or removed from a group, keeps receiving
content messages (they carry the sync token only, no data) until the
registration expires, when the rights rules still grant the read. A client can
remove the registration, or `--push-rotate-key` drops all of them.

A registration stores the property names of its `property-update` trigger, but
they are not used to filter: any `PROPPATCH` of the collection sends a property
message to every registration that asked for property updates.

Known limits: 
- a shared collection cannot be subscribed. 
- Deleting a principal does not notify the registrations below it. 
- A registration stays on its path after a `MOVE` or `DELETE` of the collection, so a calendar created there later inherits it. 
- A message still waiting for the merge delay is lost at shutdown. 
- The sync token of a message costs a full listing of the collection.

Messages are sent by a background thread, so a push service never delays a
request and the server must run threads (uWSGI needs `--enable-threads`). Once its name is resolved, a push service gets 10 seconds per network
operation and 20 seconds in all to answer (name resolution is not limited).
Redirects are not followed and proxy settings of the environment are
ignored. An answer of `404` or `410` removes the registration. A failure
without answer, `429` and `5xx` is retried after 30 seconds, 2 minutes and
10 minutes (a `Retry-After` of `429` or `503` is used when longer); other
failures are not retried. After the third retry nothing more is sent for that message; the next change to the collection starts again. A registration that has failed for 3 days, without a successful message in between, is removed the next time messages are sent. A registration that nothing was sent to stays. A `Retry-After` is capped at one day.

##### enabled

_(>= 3.9.4)_

`auto`, `true` or `false`. `auto` turns push on if the `pywebpush` and
`py_vapid` modules are found. `true` does the same, but logs an error
if they are missing. `false` turns push off.

Creating and rotating the VAPID key need hard links in `[storage]
filesystem_folder`, which VFAT and exFAT do not support. Without them and without
an existing key, push stays off and an error is logged at startup; set
`enabled` to `false` to avoid the error. With an existing key push runs, but
`--push-rotate-key` fails and changes nothing.

Default: auto

##### max_lifetime

_(>= 3.9.4)_

Longest lifetime of a push registration in seconds. Values below 259200
(3 days) are raised to 259200 and a warning is logged.

Default: 2592000

##### merge_delay

_(>= 3.9.4)_

Seconds to wait after a change before the push message is sent, so that
changes in a short time make one push message. A larger value means fewer
messages and a later notification. `0` sends the message at once without waiting to merge, but then also.

Default: 5

##### subject

_(>= 3.9.4)_

The VAPID subject claim sent to push services: a `mailto:` address or
a https URL.

Default: https://radicale.org

##### allow_private_targets

_(>= 3.9.4)_

Allow push targets on private, loopback and link-local addresses, and
skip the address check of a registration. Keep it off unless the push
service runs inside your network.

Default: False

#### [reporting]

##### max_expand_occurrence

_(>= 3.7.8)_

When returning an expanded report, a list of occurrences are
generated based on a given time frame. Large time frames could
generate a lot of occurrences based on the time frame supplied. This
setting limits the lookup to prevent potential denial of service
attacks on large time frames. If the limit is reached, an HTTP error
is thrown instead of returning the results.

Default: `10000`

##### max_freebusy_occurrence

_(>= 3.2.3)_

When returning a free-busy report, a list of busy time occurrences are
generated based on a given time frame. Large time frames could
generate a lot of occurrences based on the time frame supplied. This
setting limits the lookup to prevent potential denial of service
attacks on large time frames. If the limit is reached, an HTTP error
is thrown instead of returning the results.

Default: `10000`

##### max_expand_occurrence_size

_(>= 3.9.5)_

When returning an expanded report, a list of occurrences are
generated based on a given time frame. Large time frames could
generate a lot of occurrences based on the time frame supplied. This
setting limits the size to prevent potential denial of service
attacks on large time frames. If the size limit is reached, an HTTP error
is thrown instead of returning the results.

Default: `10000000` (10 Mbyte)

##### max_freebusy_occurrence_size

_(>= 3.9.5)_

When returning a free-busy report, a list of busy time occurrences are
generated based on a given time frame. Large time frames could
generate a lot of occurrences based on the time frame supplied. This
setting limits the size to prevent potential denial of service
attacks on large time frames. If the size limit is reached, an HTTP error
is thrown instead of returning the results.

Default: `10000000` (10 Mbyte)

##### freebusy_view_past_days

_(>= 3.8.2)_

Number of days before today included in the default window of the
read-only free/busy view (`GET` or `HEAD` with `?view=freebusy`). The
window starts at midnight UTC. `0` starts the window at midnight UTC
today. A request that provides both `start` and `end`
(`YYYYMMDDTHHMMSSZ`) overrides this default and
`freebusy_view_future_days`.

Default: `365`

##### freebusy_view_future_days

_(>= 3.8.2)_

Number of days after today included in the default window of the
read-only free/busy view. The window ends at midnight UTC that many
days ahead. `0` ends the window at midnight UTC today.

Default: `365`

A share-by-token can omit `?view=freebusy`. Set that token's Actions
config `view` to `freebusy`. Plain `GET` and `HEAD` of the token then
use this view, including an optional `start` and `end`. Any other
`view` value is rejected. Other methods keep the token permissions.
See [Collection Sharing](https://github.com/Kozea/Radicale/blob/master/SHARING.md).

`?view=freebusy` returns one `VEVENT` per merged busy period so clients
that ignore `VFREEBUSY` (Google Calendar "From URL", Outlook) can show
busy time. Each event has `SUMMARY` `Busy`, or `Tentative` when the
period is `BUSY-TENTATIVE`, `DTSTART` and `DTEND` in UTC,
`TRANSP:OPAQUE`, and `CLASS:PUBLIC`. `FREE` periods and transparent
events are omitted. The `UID` is a UUID from the SHA-256 of the stored
collection path, the UTC start and end, and the busy type, so it stays
the same while that period stays the same. Source summaries,
descriptions, locations, attendees, and UIDs are omitted. `start`,
`end`, `freebusy_view_past_days`, `freebusy_view_future_days`, and
`max_freebusy_occurrence` apply. Permission `f` is enough. The download
name ends in `-busy.ics`.

`format=vfreebusy` returns one `VFREEBUSY`. `format=vevent` is the same
document as omitting `format`. Any other `format` value is rejected.

Example: `?view=freebusy`

The Web UI free/busy link under each calendar is this URL.
`format=vfreebusy` still returns one `VFREEBUSY`.

A share-by-token can set Actions config `format` to `vfreebusy`. When
the request omits `format`, the response is busy events. A `format` on
the query overrides the token. Map shares ignore the stored `format`;
an omitted `format` is busy events.

#### [sharing]

_(>= 3.7.0)_

See also [Collection Sharing](https://github.com/Kozea/Radicale/blob/master/SHARING.md).

##### type

_(>= 3.7.0)_

Sharing database type

One of:
 * `none`
 * `csv`
 * `files`

Default: `none` (implicit disabling the feature)

##### database_path

_(>= 3.7.0)_

Sharing database path

Default:
 * type `csv`: `(filesystem_folder)/collection-db/sharing.csv`
 * type `files`: `(filesystem_folder)/collection-db/files`

##### collection_by_token

_(>= 3.7.0)_

Share collection by token

Default: `false`

##### collection_by_map

_(>= 3.7.0)_

Share collection by map

Default: `false`

##### permit_create_token

_(>= 3.7.0)_

Permit create of token-based sharing

Default: `false`

* If `False` it can be explicitly granted by *rights* permissions: `T`
* If `True` it can be explicitly forbidden by *rights* permissions: `t`

##### permit_create_map

_(>= 3.7.0)_

Permit create of map-based sharing

One of `true`, `self` _(>= 3.9.1)_ or `false`

Default: `false`

* `self` permits map-based sharing to self only, e.g. for a birthday calendar, without permitting sharing with other users:
  the share must be for the owner (`User` is the owner) and in the owner's own folder
* If `False` or `self` it can be explicitly granted by *rights* permissions: `M`
* If `True` or `self` it can be explicitly forbidden by *rights* permissions: `m`
* If `True` or `False` it can be explicitly limited to self by *rights* permissions: `S` _(>= 3.9.1)_

##### permit_create_map_for_group

_(>= 3.9.3)_

Permit create of map-based sharing for group

Default: `false`

* If `False` it can be explicitly granted by *rights* permissions: `G`
* If `True` it can be explicitly forbidden by *rights* permissions: `g`

##### permit_properties_overlay

_(>= 3.7.0)_

Permit (limited) properties overlay by user of shared collection

Default: `false`

* If `False` it can be explicitly granted by *share* permissions: `P`
* If `True` it can be explicitly forbidden by *share* permissions: `p`

share-by-group/realm: always forbidden (_>= 3.8.0_)

##### enforce_properties_overlay

_(>= 3.7.0)_

Enforce properties overlay even on write access

Default: `true`

* If `False` it can be explicitly enforced by *share* permissions: `E`
* If `True` it can be explicitly forbidden by *share* permissions: `e`

share-by-group/realm: always forbidden (_>= 3.8.0_)

##### default_permissions_create_token

_(>= 3.7.0)_

Default permissions for create token-based sharing

Default: `r` _(< 3.7.1)_ / `rp` _(>= 3.7.1)_

Supported: `rfwEePp`

##### default_permissions_create_map

_(>= 3.7.0)_

Default permissions for map-based sharing

Default: `r`

Supported: `rfwEePp`

##### conversion_bday_summary_template

_(>= 3.7.5)_

Global template for summary of conversion "bday"

Default: `[{n:f} {n:g}|{fn}|{nickname}] ({year}) (BDAY)`

Supported placeholders (data used from VCARD)
 * `{year}`: year of birthday (RFC6350#6.2.5)
 * `{month}`: month of birthday (RFC6350#6.2.5)
 * `{day}`: day of birthday (RFC6350#6.2.5)
 * `{fn}`: full name (RFC6350#6.2.1)
 * `{n:f}`: family name (RFC6350#6.2.2)
 * `{n:g}`: given name (RFC6350#6.2.2)
 * `{n:a}`: additional name (RFC6350#6.2.2)
 * `{nickname}`: nick name (RFC6350#6.2.3)

Supported extra placeholders
 * `{age}`: age, toggles to creation of single events instead using RRULE (only active if year + age_max >= current year)

Fallback is supported if placeholders inside `[...|...]` (first successful resolved one is used)

##### conversion_bday_description_template

_(>= 3.7.5)_

Global template for description of conversion "bday"

Default: `BDAY={year}-{month}-{day}`

Supported placeholders see `conversion_bday_summary_template`

##### conversion_bday_alarm_trigger_template

_(>= 3.7.5)_

Global template for alarm trigger of conversion "bday"

Default: ``

Supported format: `TIMEDELTA;DESCRIPTION` (separated by `$` if more alarms should be generated)

Supported format for `TIMEDELTA`: `[+-]?[0-9]+[WDHM]`

Supported placeholders for `DESCRIPTION` see `conversion_bday_summary_template`

##### conversion_bday_categories

_(>= 3.7.5)_

Global categories of conversion "bday", separated by `,`

Default: `Birthday`

##### conversion_bday_age_max

_(>= 3.7.5)_

Global max limit of "bday" age, only active in case of `{age}` is used as placeholder

Default: `99`

## Supported Clients

Radicale has been tested with:

* [Android](https://android.com/) with
  [DAVx⁵](https://www.davx5.com/) (formerly DAVdroid),
  [KashCal](https://f-droid.org/packages/org.onekash.kashcal) or
  [DAVsky](https://rypox.com/davsky),
* [OneCalendar](https://www.onecalendar.nl/)
* [GNOME Calendar](https://wiki.gnome.org/Apps/Calendar),
  [Contacts](https://wiki.gnome.org/Apps/Contacts) and
  [Evolution](https://wiki.gnome.org/Apps/Evolution)
* [KDE PIM Applications](https://kontact.kde.org/),
  [KDE Merkuro](https://apps.kde.org/de/merkuro/)
* [Mozilla Thunderbird](https://www.mozilla.org/thunderbird/) ([Thunderbird/Radicale](https://github.com/Kozea/Radicale/wiki/Client-Thunderbird)) with
  [CardBook](https://addons.mozilla.org/thunderbird/addon/cardbook/) and
  [Lightning](https://www.mozilla.org/projects/calendar/)
* [InfCloud](https://www.inf-it.com/open-source/clients/infcloud/) ([InfCloud/Radicale](https://github.com/Kozea/Radicale/wiki/Client-InfCloud)),
  [CalDavZAP](https://www.inf-it.com/open-source/clients/caldavzap/),
  [CardDavMATE](https://www.inf-it.com/open-source/clients/carddavmate/) and
  [Open Calendar](https://github.com/algoo/open-calendar/)
* [Natel](https://natel.app/) (web, contacts only)
* [pimsync](https://pimsync.whynothugo.nl/) ([pimsync/Radicale](https://github.com/Kozea/Radicale/wiki/Client-pimsync))
* [Deckloud Calendar](https://deckloud.com/calendar/) (CalDAV: calendars and tasks)

Many clients do not support the creation of new calendars and address books.
You can use Radicale's web interface
(e.g. <http://localhost:5232>) to create and manage address books and calendars.

In some clients, it is sufficient to simply enter the URL of the Radicale server
(e.g. `http://localhost:5232`) and your username. In others, you have to
enter the URL of the collection directly (e.g. `http://localhost:5232/user/calendar`).

Some clients (notably macOS's Calendar.app) may silently refuse to include
account credentials over unsecured HTTP, leading to unexpected authentication
failures. In these cases, you want to make sure the Radicale server is
[accessible over HTTPS](#ssl).

#### DAVx⁵

Enter the URL of the Radicale server (e.g. `http://localhost:5232`) and your
username. DAVx⁵ will show all existing calendars and address books and you
can create new ones.

#### DAVsky

Add an account and choose _Radicale_ as the provider, then enter the address of the Radicale server (e.g. `https://yourdomain:5232`), your username and your password.
DAVsky lists all existing calendars and address books, you choose which ones to sync, and they show up in the Android calendar and contacts apps.
A step-by-step guide with screenshots is on the
[DAVsky website](https://rypox.com/davsky/radicale-en.html).

#### OneCalendar

When adding account, select CalDAV account type, then enter username, password and the
Radicale server (e.g. `https://yourdomain:5232`). OneCalendar will show all
existing calendars and (FIXME: address books), you need to select which ones
you want to see. OneCalendar supports many other server types too.

#### GNOME Calendar, Contacts

GNOME 46 added CalDAV and CardDAV support to _GNOME Online Accounts_.

Open GNOME Settings, navigate to _Online Accounts_ > _Connect an Account_ > _Calendar, Contacts and Files_.
Enter the URL (e.g. `https://example.com/radicale`) and your credentials then click _Sign In_.
In the pop-up dialog, turn off _Files_. After adding Radicale in _GNOME Online Accounts_,
it should be available in GNOME Contacts and GNOME Calendar.

#### Evolution

In **Evolution** add a new calendar and address book respectively with WebDAV.
Enter the URL of the Radicale server (e.g. `http://localhost:5232`) and your
username. Clicking on the search button will list the existing calendars and
address books.

Adding CalDAV and CardDAV accounts in Evolution will automatically make them
available in GNOME Contacts and GNOME Calendar.

#### KDE PIM Applications

In **Kontact** add a _DAV Groupware resource_ to Akonadi under
_Settings > Configure Kontact > Calendar > General > Calendars_,
select the protocol (CalDAV or CardDAV), add the URL to the Radicale collections
and enter the credentials. After synchronization of the calendar resp.
addressbook items, you can manage them in Kontact.

#### Thunderbird

Add a new calendar on the network. Enter your username and the URL of the
Radicale server (e.g. `http://localhost:5232`). After asking for your password,
it will list the existing calendars.

##### Address books with CardBook add-on

Add a new address book on the network with CardDAV. Enter the URL of the
Radicale server (e.g. `http://localhost:5232`) and your username and password.
It will list your existing address books.

#### InfCloud, CalDavZAP and CardDavMATE

You can integrate InfCloud into Radicale's web interface with by simply
downloading the latest package from [InfCloud](https://www.inf-it.com/open-source/clients/infcloud/)
and extract the content into a folder named `infcloud` in `radicale/web/internal_data/`.

No further adjustments are required as content is adjusted on the fly (tested with 0.13.1).

See also [Wiki/Client InfCloud](https://github.com/Kozea/Radicale/wiki/Client-InfCloud).

#### Command line

This is not the recommended way of creating and managing your calendars and
address books. Use Radicale's web interface or a client with support for it
(e.g. **DAVx⁵**).

To create a new calendar run something like:

```bash
curl -u user -X MKCOL 'http://localhost:5232/user/calendar' --data \
'<?xml version="1.0" encoding="UTF-8" ?>
<create xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:I="http://apple.com/ns/ical/">
  <set>
    <prop>
      <resourcetype>
        <collection />
        <C:calendar />
      </resourcetype>
      <C:supported-calendar-component-set>
        <C:comp name="VEVENT" />
        <C:comp name="VJOURNAL" />
        <C:comp name="VTODO" />
      </C:supported-calendar-component-set>
      <displayname>Calendar</displayname>
      <C:calendar-description>Example calendar</C:calendar-description>
      <I:calendar-color>#ff0000ff</I:calendar-color>
    </prop>
  </set>
</create>'
```

To create a new address book run something like:

```bash
curl -u user -X MKCOL 'http://localhost:5232/user/addressbook' --data \
'<?xml version="1.0" encoding="UTF-8" ?>
<create xmlns="DAV:" xmlns:CR="urn:ietf:params:xml:ns:carddav">
  <set>
    <prop>
      <resourcetype>
        <collection />
        <CR:addressbook />
      </resourcetype>
      <displayname>Address book</displayname>
      <CR:addressbook-description>Example address book</CR:addressbook-description>
    </prop>
  </set>
</create>'
```

The collection `/USERNAME` will be created automatically, when the user
authenticates to Radicale for the first time. Clients with automatic discovery
of collections will only show calendars and address books that are direct
children of the path `/USERNAME/`.

Delete the collections by running something like:

```bash
curl -u user -X DELETE 'http://localhost:5232/user/calendar'
```

Note: requires config/option `permit_delete_collection = True`

## Internals

### Authorization and Rights

This section describes the format of the rights file for the `from_file`
authentication backend. The configuration option `file` in the `rights`
section must point to the rights file. The file is read as UTF-8
(a leading BOM is ignored).

The recommended rights method is `owner_only`. If access is granted
to calendars and address books outside the home directory of users
(that's `/USERNAME/`), clients will not detect these collections automatically,
and will not show them to the users.
This is only useful if you access calendars and address books directly via URL.

An example rights file:

```ini
# Allow reading root collection for authenticated users
[root]
user: .+
collection:
permissions: R

# Allow reading and writing principal collection (same as username)
[principal]
user: .+
collection: {user}
permissions: RW

# Allow reading and writing calendars and address books that are direct
# children of the principal collection
[calendars]
user: .+
collection: {user}/[^/]+
permissions: rw

# Allow reading and writing the collection named "common" for people in
# certain LDAP groups
[groupcal]
groups: members,directors
collection: common
permission: rw
```

The titles of the sections are ignored (but must be unique). The keys `user`
and `collection` contain regular expressions, that are matched against the
username and the path of the collection. Permissions from the first
matching section are used. If no section matches, access gets denied.

The `groups` key can be used to provide a comma-separated list of LDAP groups
which should be matched for access. In case a section has both `user` and
`groups`, either one matching will allow access in that section.

The username is empty for anonymous users. Therefore, the regex `.+` only
matches authenticated users and `.*` matches everyone (including anonymous
users).

The path of the collection is separated by `/` and has no leading or trailing
`/`. Therefore, the path of the root collection is empty.

In the `collection` regex you can use `{user}` and get groups from the `user`
regex with `{0}`, `{1}`, etc.

In consequence of the parameter substitution you have to write `{{` and `}}`
if you want to use regular curly braces in the `user` and `collection` regexes.

The following `permissions` are recognized:

* **R:** read collections (excluding address books and calendars)
* **r:** read address book and calendar collections
* **i:** subset of **r** that only allows direct access via HTTP method GET
  (CalDAV/CardDAV is susceptible to expensive search requests)
* **f:** read the free-busy time of a calendar, without event details
  (**r** includes this). `GET` and `HEAD` with `?view=freebusy` return
  one `VEVENT` per busy period. `format=vfreebusy` returns one
  `VFREEBUSY`
* **W:** write collections (excluding address books and calendars)
* **w:** write address book and calendar collections
* **D:** allow deleting (or moving) a collection in case `permit_delete_collection=False` _(>= 3.3.0)_
* **d:** deny deleting (or moving) a collection in case `permit_delete_collection=True` _(>= 3.3.0)_
* **O:** allow overwriting a collection in case `permit_overwrite_collection=False` _(>= 3.3.0)_
* **o:** deny overwriting a collection in case `permit_overwrite_collection=True` _(>= 3.3.0)_
* **T:** permit create of token-based sharing of collection in case `permit_create_token=False` _(>= 3.7.0)_
* **t:** deny create of token-based sharing of collection in case `permit_create_token=True` _(>= 3.7.0)_
* **M:** permit create of map-based sharing of collection in case `permit_create_map=False` or `self` _(>= 3.7.0)_
* **m:** deny create of map-based sharing of collection in case `permit_create_map=True` or `self` _(>= 3.7.0)_
* **S:** permit create of map-based sharing of collection to self only, whatever `permit_create_map` is _(>= 3.9.1)_
* **P:** permit properties overlay in case permit_properties_overlay=False _(>= 3.7.0)_
* **p:** deny properties overlay in case permit_properties_overlay=True _(>= 3.7.0)_
* **E:** enable enforce properties overlay in case enforce_properties_overlay=False _(>= 3.7.0)_
* **e:** disable enforce of properties overlay in case enforce_properties_overlay=True _(>= 3.7.0)_
* **l:** lock properties (disable write-properties) _(>= 3.8.4)_

### Storage

This document describes the layout and format of the file system storage,
the `multifilesystem` backend.

It is safe to access and manipulate the data by hand or with scripts.
Scripts can be invoked manually, periodically (e.g. using
[cron](https://manpages.debian.org/unstable/cron/cron.8.en.html)) or after each
change to the storage with the configuration option `hook` in the `storage`
section (e.g. [Versioning collections with Git](#versioning-collections-with-git)).

#### Layout

The file system comprises the following files and folders:
* `.Radicale.lock`: The lock file for locking the storage.
* `collection-root`: This folder contains all collections and items.

Each collection is represented by a folder. This folder may contain the file
`.Radicale.props` with all WebDAV properties of the collection encoded
as [JSON](https://en.wikipedia.org/wiki/JSON).

Each item in a calendar or address book collection is represented by
a file containing the item's iCalendar resp. vCard data.

All files and folders, whose names start with a dot but not with `.Radicale.`
(internal files) are ignored.

Syntax errors in any of the files will cause all requests accessing
the faulty data to fail. The logging output should contain the names of the
culprits.

Caches and sync-tokens are stored in the `.Radicale.cache` folder inside of
collections.
This folder may be created or modified, while the storage is locked for shared
access.
In theory, it should be safe to delete the folder. Caches will be recreated
automatically and clients will be told that their sync-token is not valid
anymore.

You may encounter files or folders that start with `.Radicale.tmp-`.
Radicale uses them for atomic creation and deletion of files and folders.
They should be deleted after requests are finished but it is possible that
they are left behind when Radicale or the computer crashes.
You can safely delete them.

#### Locking

When the data is accessed by hand or by an externally invoked script,
the storage must be locked. The storage can be locked for exclusive or
shared access. It prevents Radicale from reading or writing the file system.
The storage is locked with exclusive access while the `hook` runs.

##### Linux shell scripts

Use the
[flock](https://manpages.debian.org/unstable/util-linux/flock.1.en.html)
utility to acquire exclusive or shared locks for the commands you want to run
on Radicale's data.

```bash
# Exclusive lock for COMMAND
$ flock --exclusive /path/to/storage/.Radicale.lock COMMAND
# Shared lock for COMMAND
$ flock --shared /path/to/storage/.Radicale.lock COMMAND
```

##### Linux and MacOS

Use the
[flock](https://manpages.debian.org/unstable/manpages-dev/flock.2.en.html)
syscall. Python provides it in the
[fcntl](https://docs.python.org/3/library/fcntl.html#fcntl.flock) module.

##### Windows

Use
[LockFile](https://msdn.microsoft.com/en-us/library/windows/desktop/aa365202%28v=vs.85%29.aspx)
for exclusive access or
[LockFileEx](https://msdn.microsoft.com/en-us/library/windows/desktop/aa365203%28v=vs.85%29.aspx)
which also supports shared access. Setting `nNumberOfBytesToLockLow` to `1`
and `nNumberOfBytesToLockHigh` to `0` works.

#### Manually creating collections

To create a new collection, you need to create the corresponding folder in the
file system storage (e.g. `collection-root/user/calendar`).
To indicate to Radicale and clients that the collection is a calendar, you have to
create the file ``.Radicale.props`` with the following content in the folder:

```json
{"tag": "VCALENDAR"}
```

The calendar is now available at the URL path (e.g. ``/user/calendar``).
For address books ``.Radicale.props`` must contain:

```json
{"tag": "VADDRESSBOOK"}
```

Calendar and address book collections must not have any child collections.
Clients with automatic discovery of collections will only show calendars and
address books that are direct children of the path `/USERNAME/`.

Delete collections by deleting the corresponding folders.

### Logging overview

Radicale logs to `stderr`. The verbosity of the log output can be controlled
with `--debug` command line argument or the `level` configuration option in
the [logging](#logging) section.

### Architecture

Radicale is a small piece of software, but understanding it is not as
easy as it seems. But don't worry, reading this short section is enough to
understand what a CalDAV/CardDAV server is, and how Radicale's code is
organized.

#### Protocol overview

Here is a simple overview of the global architecture for reaching a calendar or
an address book through network:

| Part     | Layer                    | Protocol or Format                 |
|----------|--------------------------|------------------------------------|
| Server   | Calendar/Contact Storage | iCal/vCard                         |
| ''       | Calendar/Contact Server  | CalDAV/CardDAV Server              |
| Transfer | Network                  | CalDAV/CardDAV (HTTP + TLS)        |
| Client   | Calendar/Contact Client  | CalDAV/CardDAV Client              |
| ''       | GUI                      | Terminal, GTK, Web interface, etc. |

Radicale is **only the server part** of this architecture.

Please note:

* CalDAV and CardDAV are extension protocols of WebDAV,
* WebDAV is an extension of the HTTP protocol.

Radicale being a CalDAV/CardDAV server, can also be seen as a special WebDAV
and HTTP server.

Radicale is **not the client part** of this architecture. It means that
Radicale never draws calendars, address books, events and contacts on the
screen. It only stores them and give the possibility to share them online with
other people.

If you want to see or edit your events and your contacts, you have to use
another software called a client, that can be a "normal" applications with
icons and buttons, a terminal or another web application.

#### Code Architecture

The ``radicale`` package offers the following modules.

* `__init__`
  : Contains the entry point for WSGI.

* `__main__`
  : Provides the entry point for the ``radicale`` executable and
  includes the command line parser. It loads configuration files from
  the default (or specified) paths and starts the internal server.

* `app`
  : This is the core part of Radicale, with the code for the CalDAV/CardDAV
  server. The code managing the different HTTP requests according to the
  CalDAV/CardDAV specification can be found here.

* `auth`
  : Used for authenticating users based on username and password, mapping
  usernames to internal users and optionally retrieving credentials from
  the environment.

* `config`
  : Contains the code for managing configuration and loading settings from files.

* `ìtem`
  : Internal representation of address book and calendar entries. Based on
  [VObject](https://github.com/py-vobject/vobject/).

* `log`
  : The logger for Radicale based on the default Python logging module.

* `rights`
  : This module is used by Radicale to manage access rights to collections,
  address books and calendars.

* `server`
: The integrated HTTP server for standalone use.

* `storage`
  : This module contains the classes representing collections in Radicale and
  the code for storing and loading them in the filesystem.

* `sharing`
  : This module contains the classes representing collection sharing. _(>= 3.7.0)_

* `web`
  : This module contains the web interface.

* `utils`
  : Contains general helper functions.

* `httputils`
  : Contains helper functions for working with HTTP.

* `pathutils`
  : Helper functions for working with paths and the filesystem.

* `xmlutils`
  : Helper functions for working with the XML part of CalDAV/CardDAV requests
  and responses. It's based on the ElementTree XML API.

### Plugins

Radicale can be extended by plugins for authentication, rights management and
storage. Plugins are **python** modules.

#### Getting started with plugin development

To get started we walk through the creation of a simple authentication
plugin, that accepts login attempts with a static password.

The easiest way to develop and install **python** modules is
[Distutils](https://docs.python.org/3/distutils/setupscript.html).
For a minimal setup create the file `setup.py` with the following content
in an empty folder:

```python
#!/usr/bin/env python3

from distutils.core import setup

setup(name="radicale_static_password_auth",
      packages=["radicale_static_password_auth"])
```

In the same folder create the sub-folder `radicale_static_password_auth`.
The folder must have the same name as specified in `packages` above.

Create the file `__init__.py` in the `radicale_static_password_auth` folder
with the following content:

```python
from radicale.auth import BaseAuth
from radicale.log import logger

PLUGIN_CONFIG_SCHEMA = {"auth": {
    "password": {"value": "", "type": str}}}


class Auth(BaseAuth):
    def __init__(self, configuration):
        super().__init__(configuration.copy(PLUGIN_CONFIG_SCHEMA))

    def _login(self, login, password):
        # Get password from configuration option
        static_password = self.configuration.get("auth", "password")
        # Check authentication
        logger.info("Login attempt by %r with password %r",
                    login, password)
        if password == static_password:
            return login
        return ""
```

Install the python module by running the following command in the same folder
as `setup.py`:

```bash
python3 -m pip install .
```

To make use this great creation in Radicale, set the configuration option
`type` in the `auth` section to `radicale_static_password_auth`:

```ini
[auth]
type = radicale_static_password_auth
password = secret
```

You can uninstall the module with:

```bash
python3 -m pip uninstall radicale_static_password_auth
```

#### Authentication plugins

This plugin type is used to check login credentials.
The module must contain a class `Auth` that extends
`radicale.auth.BaseAuth`. Take a look at the file `radicale/auth/__init__.py`
in Radicale's source code for more information.

#### Rights management plugins

This plugin type is used to check if a user has access to a path.
The module must contain a class `Rights` that extends
`radicale.rights.BaseRights`. Take a look at the file
`radicale/rights/__init__.py` in Radicale's source code for more information.

#### Web plugins

This plugin type is used to provide the web interface for Radicale.
The module must contain a class `Web` that extends
`radicale.web.BaseWeb`. Take a look at the file `radicale/web/__init__.py` in
Radicale's source code for more information.

#### Storage plugins

This plugin is used to store collections and items.
The module must contain a class `Storage` that extends
`radicale.storage.BaseStorage`. Take a look at the file
`radicale/storage/__init__.py` in Radicale's source code for more information.

## Contribute

#### Report Bugs

Found a bug? Want a new feature? Report a new issue on the
[Radicale bug-tracker](https://github.com/Kozea/Radicale/issues).

#### Hack

Interested in hacking? Feel free to clone the
[git repository on GitHub](https://github.com/Kozea/Radicale) if you want to
add new features, fix bugs or update the documentation.

#### Documentation

To change or complement the documentation create a pull request to
[DOCUMENTATION.md](https://github.com/Kozea/Radicale/blob/master/DOCUMENTATION.md).

## Download

#### PyPI

Radicale is [available on PyPI](https://pypi.python.org/pypi/Radicale/). To
install, just type as superuser:

```bash
python3 -m pip install --upgrade radicale
```

#### Git Repository

If you want the development version of Radicale, take a look at the
[git repository on GitHub](https://github.com/Kozea/Radicale/), or install it
directly with:

```bash
python3 -m pip install --upgrade https://github.com/Kozea/Radicale/archive/master.tar.gz
```

You can also download the content of the repository as an
[archive](https://github.com/Kozea/Radicale/tarball/master).

#### Source Packages

You can find the source packages of all releases on
[GitHub](https://github.com/Kozea/Radicale/releases).

#### Docker

Radicale is available as a Docker image for platforms `linux/amd64` and `linux/arm64` on:

* [Docker Hub](https://hub.docker.com/r/kozea/radicale), and
* [GitHub's Container Registry](https://github.com/Kozea/Radicale/pkgs/container/radicale)

Here are the steps to install Radicale via Docker Compose:

1. Create required directories

    Create a directory to store the data, configuration and compose file.

    For example, assuming `./radicale`:

    ```bash
    $ mkdir radicale
    $ cd radicale
    ```
    Create directories to store data and configuration.

    For example, assuming data directory as `./data` and configuration directory as `./config`:

    ```bash
    $ mkdir config data
    ```

2. Download the compose file

    ```bash
    $ wget https://raw.githubusercontent.com/Kozea/Radicale/refs/heads/master/compose.yaml
    ```

    The compose file assumes `./config` and `./data` directories. Review the file and modify as needed.

3. Create Radicale configuration file as necessary

    Create a new configuration file or place an existing one in the `./config` directory.


    **Note**: This section demonstrates only basic steps to setup Radicale using `docker compose`. For details on configuring Radicale, including authentication, please refer to the documentation for [Basic Configuration](#basic-configuration) or detailed [Configuration](#configuration)


4. Start Radicale

    ```bash
    $ docker compose up -d
    ```

    This will start the Radicale container in detached mode.


    To view the logs of the running container, run:

    ```bash
    $ docker compose logs -f
    ```

    To stop the container, run this from the current directory:

    ```bash
    $ docker compose down
    ```

##### Users from an environment variable

Instead of mounting a `users` file, Docker Compose can create it from an
environment variable with a
[secret](https://docs.docker.com/reference/compose-file/secrets/). The file
is created again on each start, so the variable stays the only place to
edit users. The image does not need any change:

```yaml
services:
  radicale:
    image: ghcr.io/kozea/radicale:stable
    ports:
      - 5232:5232
    volumes:
      - ./data:/var/lib/radicale
    secrets:
      - users
    command:
      - --hosts=0.0.0.0:5232,[::]:5232
      - --auth-type=htpasswd
      - --auth-htpasswd-filename=/run/secrets/users

secrets:
  users:
    environment: RADICALE_USERS
```

`RADICALE_USERS` holds the content of an htpasswd file, one `user:password`
line per user. Put it in a `.env` file next to `compose.yaml`, in single
quotes so that Compose leaves the `$` of the hashes alone:

```
RADICALE_USERS='alice:$2y$05$...
bob:$2y$05$...'
```

Generate a line with the `htpasswd` tool shipped in the image:

```bash
$ docker run --rm --entrypoint htpasswd ghcr.io/kozea/radicale:stable -nbB alice 'password'
```

With the default `htpasswd_encryption = autodetect`, a line with a plain-text
password works too, but it is not recommended.

Options given on the command line override the configuration file, so this
works alongside a mounted `/etc/radicale/config`. On Kubernetes, a `Secret`
mounted as a file and passed with `--auth-htpasswd-filename` does the same.

Without Compose, `docker run` cannot turn a variable into a file. Mount the
users file instead, at the default `htpasswd_filename`:

```bash
$ docker run -p 5232:5232 -v ./users:/etc/radicale/users:ro ghcr.io/kozea/radicale:stable \
    --hosts=0.0.0.0:5232,[::]:5232 --auth-type=htpasswd
```

##### Available tags

* `stable`: Points to the latest stable release. This is recommended for most users.
* Major.Minor.Patch (e.g. `3.6.1`): Points to a specific release version.
* Major.Minor (e.g. `3.6`): Tracks the latest release for a minor version.
* Major (e.g. `3`): Tracks the latest release for a major version.
* nightly tags (e.g. `nightly-20260206`): Nightly builds.
* `latest`: Points to the most recent build. In most cases, this is nightly.

#### Linux Distribution Packages

>[!CAUTION]
> Check that package is well-maintained to avoid use of buggy or even insecure version!

Radicale has been packaged for:

* [ArchLinux](https://www.archlinux.org/packages/extra/any/radicale/) by
  David Runge
* [Debian](https://packages.debian.org/radicale) by Jonas Smedegaard
  * see also [Wiki/Installing on Debian or Ubuntu Linux](https://github.com/Kozea/Radicale/wiki/Installing-on-Debian-or-Ubuntu-Linux)
* [Ubuntu](https://packages.ubuntu.com/radicale) by the MOTU and Jonas
  Smedegaard
  * see also [Wiki/Installing on Debian or Ubuntu Linux](https://github.com/Kozea/Radicale/wiki/Installing-on-Debian-or-Ubuntu-Linux)
* [Gentoo](https://packages.gentoo.org/packages/www-apps/radicale)
  by René Neumann, Maxim Koltsov and Manuel Rüger
* [Fedora/EnterpriseLinux](https://src.fedoraproject.org/rpms/radicale) by Jorti
  and Peter Bieringer
* [Mageia](https://madb.mageialinux-online.org/show?distribution=cauldron&architecture=x86_64&graphical=0&rpm=radicale&exact=1)
  by Jani Välimaa
* [OpenBSD](https://openports.eu/ports/productivity/radicale) by Sergey Bronnikov,
  Stuart Henderson and Ian Darwin
* [openSUSE](https://software.opensuse.org/package/Radicale)
  by Ákos Szőts and Rueckert
* [Slackware](https://schoepfer.info/slackware.xhtml#packages-network) by
  Johannes Schöpfer
* [Trisquel](https://packages.trisquel.org/search?keywords=radicale)

Radicale is also
[available on Cloudron](https://cloudron.io/button.html?app=org.radicale.cloudronapp2).

If you are interested in creating packages for other Linux distributions, read
the ["Contribute" section](#contribute).

## About

#### Main Goals

Radicale is a complete calendar and contact storing and manipulating
solution. It can store multiple calendars and multiple address books.

Calendar and contact manipulation is available from both local and distant
accesses, possibly limited through authentication policies.

It aims to be a lightweight solution, easy to use, easy to install, easy to
configure. As a consequence, it requires few software dependencies and is
preconfigured to work out-of-the-box.

Radicale is written in Python. It runs on most of the UNIX-like platforms
(Linux, \*BSD, macOS) and Windows. It is free and open-source software.

#### What Radicale Will Never Be

Radicale is a server, not a client. No interfaces will be created to work with
the server.

CalDAV and CardDAV are not perfect protocols. We think that their main problem
is their complexity, that is why we decided not to implement the whole standard
but just enough to understand some of its client-side implementations.

CalDAV and CardDAV are the best open standards available, and they are quite
widely used by both clients and servers. We decided to use it, and we will not
use another one.

#### Technical Choices

Important global development choices have been decided before writing
code. They are very useful to understand why the Radicale Project is different
from other CalDAV and CardDAV servers, and why features are included or not in
the code.

##### Oriented to Calendar and Contact User Agents

Calendar and contact servers work with calendar and contact clients, using a
defined protocol. CalDAV and CardDAV are good protocols, covering lots of
features and use cases, but it is quite hard to implement fully.

Some calendar servers have been created to follow the CalDAV and CardDAV RFCs
as much as possible: [Davical](http://www.davical.org/),
[Baïkal](http://sabre.io/baikal/) and
[Darwin Calendar Server](http://trac.calendarserver.org/), for example, are
much more respectful of CalDAV and CardDAV and can be used with many clients.
They are very good choices if you want to develop and test new CalDAV clients,
or if you have a possibly heterogeneous list of user agents.

Even if it tries it best to follow the RFCs, Radicale does not and **will not**
blindly implement the CalDAV and CardDAV standards. It is mainly designed to
support the CalDAV and CardDAV implementations of different clients.

##### Simple

Radicale is designed to be simple to install, simple to configure, simple to
use.

The installation is very easy, particularly with Linux: one dependency, no
superuser rights needed, no configuration required, no database. Installing and
launching the main script out-of-the-box, as a normal user, are often the only
steps to have a simple remote calendar and contact access.

Contrary to other servers that are often complicated, require high privileges
or need a strong configuration, the Radicale Server can (sometimes, if not
often) be launched in a couple of minutes, if you follow the
[tutorial](#simple-5-minute-setup).

##### Lazy

The CalDAV RFC defines what must be done, what can be done and what cannot be
done. Many violations of the protocol are totally defined and behaviors are
given in such cases.

Radicale often assumes that the clients are perfect and that protocol
violations do not exist. That is why most of the errors in client requests have
undetermined consequences for the lazy server that can reply good answers, bad
answers, or even no answer.

#### History

Radicale has been started as a (free topic) stupid school project replacing
another (assigned topic) even more stupid school project.

At the beginning, it was just a proof-of-concept. The main goal was to write a
small, dirty and simple CalDAV server working with Lightning, using no external
libraries. That's how we created a piece of code that's (quite) easy to
understand, to use and to hack.

The [first lines](https://github.com/Kozea/Radicale/commit/b1591aea) have been
added to the SVN (!) repository as I was drinking (many) beers at the very end
of 2008 (Python 2.6 and 3.0 were just released). It's now packaged for a
growing number of Linux distributions.

And that was fun going from here to there thanks to you!
