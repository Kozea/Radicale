# Changelog

## 3.9.5.dev
* Remove: `[sharing]` API input support `application/x-www-form-urlencoded` for security reasons (CSRF)
* Fix: the `imap` authentication backend closes its connection also after a failed login or a timeout
* Add: [push] section to configure WebDAV-Push support. Radicale now depends on `pywebpush` and `py-vapid` on Python 3.10 and later (PyPy: 3.11 and later); elsewhere push stays off. `OPTIONS` advertises `webdav-push` and `PROPFIND` returns `transports`, `topic` and `supported-triggers` on calendars, address books and principals. A client registers with `POST` of a `push-register` on a collection and removes the registration with `DELETE` on `/.push/<id>`; targets that are not public `https` hosts are refused unless `allow_private_targets` is set. Push messages are merged, sent by a background thread with retries, and registrations are removed on `404`/`410` or after failing for 3 days. `PUT`, `DELETE`, `PROPPATCH`, `MKCOL`, `MKCALENDAR`, `MOVE` and a `POST` to the schedule outbox queue messages for the registered triggers only, and a `Push-Dont-Notify` request header leaves registrations out of a message. A user and a collection hold at most 50 registrations each. `radicale --push-rotate-key` replaces the VAPID key and tells the clients to register again (it warns that a running server keeps the old key until it is restarted)
* Fix: keep timezone serialization scoped to its calendar during whole-calendar PUTs
* Fix: preserve supplied, unambiguous `VTIMEZONE` definitions when splitting a whole-calendar `PUT` into resources, where the native resources and size limits allow it
* Add: `[hook]` `new_or_added_to_event_subject`, `deleted_or_removed_from_event_subject` and `updated_event_subject` make the subject of the event notification emails configurable with the same `$placeholders` as the body templates. The defaults are the previous fixed subject lines
* Add: `[hook] itip_outbox` (default `False`): a pragmatic subset of the RFC 6638 schedule outbox. With it on, a user's own principal reports `schedule-outbox-URL`, and a `POST` of an iTIP `METHOD:REPLY` to `/.outbox/<user>/`, authenticated as that user, applies the reply's `PARTSTAT` to the poster's own attendee lines in the organizer's local event (a user denied by the `[rights]` file gets nothing, and an organizer address mapped to several users refuses the reply rather than guessing). No off-server relay, no schedule inbox, no `calendar-auto-schedule` DAV advertisement; DOCUMENTATION.md lists the deviations from the RFC
* Add: `[hook] itip_outbox_relay_users` (default empty): usernames that may post an iTIP `METHOD:REPLY` to their own schedule outbox on behalf of any one attendee, so that a separate program can record the replies guests send by email
* Fix: the end of an occurrence is capped at the year 9999. It failed a `REPORT` with "date value out of range", e.g. with a time-range filter on the `VALARM` of a yearly all-day event on December 31, and a `PUT` of a finite recurrence or a single event that ends after that year
* Fix: a `REPORT` with a time-range or property filter on `VALARM` checks all alarms of an event or todo, not only the first, no longer skips a recurring event because one overwritten recurrence has no alarm, and applies a `prop-filter` to the alarms instead of the event. An offset on a todo without dates no longer fails the `REPORT`, and an absolute trigger without timezone is taken as UTC
* Fix: a `REPORT` with a time-range filter on `VALARM` finds an alarm exactly at the start of the time range
* Fix: limit the work to expand the recurrence rules of an item, so that a rule which rarely or never matches does not keep the server busy. `PUT` rejects an item that exceeds the limit; if an `RRULE` has no end, it only looks for the first occurrence. `REPORT` and the free/busy view leave out the occurrences beyond the limit and log a warning. The limit cannot be configured, and applies in addition to `[server] max_vevent_rrule_occurrence`
* Fix: reject an item with a `VTIMEZONE` of several parts (`STANDARD` or `DAYLIGHT`) if the transitions of one of them are too close together (more than about 50 in each year) or take too much work to find. They were expanded without a limit while the item was read, so that a single event could keep the server busy
* Change: an item file that `PUT` would reject for one of these reasons is treated as a broken item (see `[storage] skip_broken_item`) when it is read and has no valid entry in the item cache
* Improve: remove the 400-year check for recurrence rules that never match (added in 3.9.3, changed in 3.9.4), as the work limit covers them. An item with such a rule is accepted if it stays within the limit, by `PUT` and when its file is read, and `REPORT` finds the occurrences of the other rules and dates of that component. If there are none, a `REPORT` for a time range with a start and an end still does not return the item
* Improve: `REPORT` and the free/busy view are faster for most repeating events with a `VTIMEZONE` (except with a time-range filter on `VALARM`), as they no longer convert the times of occurrences long before the requested time range
* Adjust: require python-dateutil >= 2.7.0
* Adjust: minimum vobject version is now 0.9.11. With older versions, a time zone definition of one user could change the times of the events of others
* Fix: a `REPORT` with a time-range filter on `VALARM` applies the offset of an alarm of a todo to `DTSTART`, or to `DUE` without `DTSTART`. It also found the alarm at an offset from the end of a todo with `DTSTART`, and one second early for a todo without
* Fix: a `REPORT` with a time-range filter or a free-busy query no longer finds an overwritten recurrence of an all-day event, todo or journal on its original day. For the first and last occurrence of an item that is already in the storage, this takes effect once its item cache is deleted or the item is uploaded again
* Fix: a `REPORT` with a time-range filter (without `expand`) or a free-busy query finds a recurring all-day event without `DTEND` or a recurring all-day journal during the whole day of an occurrence, not only at its start. For the last occurrence of an item that is already in the storage, this takes effect once its item cache is deleted or the item is uploaded again
* Fix: a `REPORT` with a time-range filter on `VALARM` applies the offset of a trigger with `RELATED=END` to the end of the event or todo instead of the start
* Improve: shift content-length check to earlier stage and apply to all (not only internal server)
* Improve: add options `max_expand_occurrence_size` and `max_freebusy_occurrence_size` with default 10 Mbyte to limit generated responses by size (and not only by number of entries)
* Fix: a `REPORT` with `expand` and a time-range filter returns an all-day event without `DTEND` or `DURATION` during the whole day, not only if the time range starts before that day, and any other event without them if the time range starts exactly with it
* Fix: a `REPORT` with `expand` no longer fails with "can't compare offset-naive and offset-aware datetimes" if the calendar has a recurring event without timezone (floating time). Its times count as UTC to find the occurrences, as for the time-range filter, and are returned without timezone. This also applies to an overwritten recurrence without timezone, whose times were taken as local time of the server and returned in UTC
* Fix: login and sync no longer fail with `500` if a client or proxy sends an unknown or malformed charset in the `Content-Type` header. Radicale now ignores that charset and uses the configured one or a fallback
* Fix: a `REPORT` that asks for an item by a name too long for the file system answers `404` for that item. It failed with `500` for all items
* Fix: `[hook] itip_enabled`: an event with a component named like a property (e.g. `BEGIN:LOCATION`) no longer fails a `PUT` or `DELETE` with `500`
* Fix: `[hook] type = email`: the reminders (`VALARM`) of an event are no longer sent to the attendees. The event attached to an email contained them, with their text and the address of an email reminder
* Fix: `[hook] itip_enabled`: no messages are sent for an event if its `ORGANIZER` is not just the address of the user. The value could contain something else as well (e.g. a link), which the attendees received. An `EMAIL` parameter, which can name another address, is left out
* Fix: `[hook] type = email`: a change by somebody who is not signed in (e.g. with a writable share link) no longer sends emails, unless `[auth] type` is `none`
* Fix: `[hook] type = email`: the UID of an event is quoted in the log. With a line break in it, a user could add lines to the log
* Fix: `[hook] type = email`: changing an event that has a `DURATION` instead of a `DTEND` no longer fails with `500` after the change was stored, and the attendees get an email about it. This happened with `itip_enabled = False`
* Improve: `[hook] itip_enabled`: emails for an event with many attendees are built much faster. The event was read again for each of them, so twice as many attendees took about four times as long
* Fix: `[hook] type = email`: emails are sent after the storage is unlocked. Until all emails for a change were sent, all other requests had to wait. Now only other changes for the same owner wait, so that their emails are sent in order (except with several server processes). A hook module derived from the email hook works the same way, and any other can ask for it with `notify_unlocked = True`
* Fix: `[hook] type = email`: problems with the mail server are logged and no longer fail the request after the change was stored. If the server could not be reached, a `PUT` or `DELETE` got `500`, and an address with e.g. an umlaut failed a `PUT` with `400`
* Fix: `[hook] type = email`: Radicale waits at most 60 seconds for each answer of the mail server. If it never answered, the request waited forever
* Change: `[hook] itip_owner_map`: a pattern has to match the username exactly. The case and spaces around the name were ignored, so that a rule for `alice` also gave her address to other users, like `Alice` or `alıce`. If a pattern has another case than the username, correct it or start it with `(?i)`
* Fix: a `REPORT` with a `comp-filter` on `VALARM` that is empty or has `is-not-defined` checks whether the event or todo has an alarm. The first matches if any recurrence has one, the second if any has none. Before, the first never matched and the second always did
* Improve: a `PROPFIND` that asks for the sync token (`D:sync-token`, `CS:getctag`) reads it from a cache instead of deriving it again. Deriving it walks every item of the collection with a file operation or two per item, and a client asks for the token on every page load; a webmail that lists the calendars of an account asks four times at once. For a collection of 1400 items that walk was 9 seconds on a small server. Only the first reader now walks and the others read what it stored. Off by default; turn it on with `[storage] cache_sync_token`, and it is not used at all when the collection folder does not keep its mtimes apart finely enough, which is measured at startup
* Improve: a look-up by `UID` (a `calendar-query` with a `prop-filter` on `UID`) drops the items that cannot match from the `UID` in the item cache, before the caller parses them. Such a filter cannot be simplified, so a collection of 1400 items was parsed with vobject to answer with a single object - 1.4 seconds on a fast machine and 4.7 seconds on a small one
* Adjustment: server/hypercorn: do not set wsgi_max_body_size to max_content_length as return code is 400 instead of 413 and no log entry occurs
* Improve: server/startup-message: add server type to log
* Improve: adjust tests to cover improved behavoir of vobject >= 0.9.14 related to invalid content
* Fix: sharing: deny paths not starting with / (anyhow not supported and causing exception)
* Fix: sharing: clear user_groups for mapped shares (avoid sharing collections permitted by group access with rights/from_file as not resolvable in case group/from_auth)
* Adjust: sharing: deny requested share permissions out of RrWw if not permitted for owner (early block on create/update, upfront of access check on request)

## 3.9.4
* Add: GitHub Actions dependency audit on pushes to master and a daily schedule
* Improve: shift sharing resolver-by-map skip for existing path to a later stage to suppress unexpected log entries
* Fix: `PUT` treats the recurrence rules of a component as infinite if any `RRULE` line has neither `COUNT` nor `UNTIL`, not only the first, and finds these parts in any case and position
* Fix: `PUT` of a `VTODO` with neither `DTSTART` nor `DUE` and a finite recurrence rule no longer fails with "'NoneType' object is not iterable"
* Fix: the `REPORT` check for recurrence rules that never match leaves a line it cannot check to the expansion instead of failing the `REPORT`
* Fix: `PUT` also checks the `EXRULE` lines of a component without `RRULE`
* Fix: the check for recurrence rules that never match ignores a `BYMONTH` value outside 1 to 12, as dateutil does, instead of failing with "bad month number"
* Fix: the check for recurrence rules that never match also covers a `VTODO` without `DTSTART`, whose rules start at `DUE`
* Fix: `PUT` also checks the later `RRULE` lines and the `EXRULE` lines for date parts that never match, not only the first `RRULE`
* Improve: the `PUT` check of `[server] max_vevent_rrule_occurrence` stops counting occurrences one past the limit, and reports that number instead of the full count
* Fix: the check for recurrence rules that never match matches `BYWEEKNO` as dateutil does, so it accepts a negative week (e.g. `BYWEEKNO=-1` for the last week of the year)
* Fix: [server] type = hypercorn: a response without a body (`HEAD`, `OPTIONS`, and the `201` and `204` of a create or an update) answers `500`. Hypercorn's WSGI wrapper sends the response head with the first chunk of the body, and Radicale returned no chunk at all for those responses
* Adjust: contrib/systemd: harden default radicale.service unit
* Fix: [server] validate_user_value/validate_path_value: the documented value `no-unicode` was refused by the configuration loader, and the only accepted spelling `unicode-none` behaved like `none`. `no-unicode` is accepted now, `unicode-none` is kept as an alias (a warning is logged on start), and both refuse characters above U+00FF (Latin-1 characters such as `é` pass, the special chars of `minimal` are only checked if the storage cannot store them, as before). A setup that runs `unicode-none` gets this check for the first time: users with such a character in the name can no longer log in (`401`), and requests addressing existing collections or items with such a name get `400` (they are still listed, but cannot be fetched, moved or deleted by their own URL). Set `none` to keep the former behaviour
* Fix: `[reporting] max_expand_occurrence` stops the expansion of a recurrence at the limit. dateutil's `rruleset.between()` ignores its count argument, so every occurrence in the requested range was generated before the limit was checked, and one REPORT with expand over a long range could keep the server busy for minutes
* Fix: [auth] htpasswd_encryption = autodetect: an entry with a hash of an unsupported method (e.g. `{SHA}...`, yescrypt `$y$...`) or a malformed hash was compared as plaintext, so the stored hash itself was the password of that user. A value that starts (optionally after whitespace) with `$<id>$` or `{<scheme>}`, followed by at least one more character, and matches no supported method is now rejected with an error in the log. A BCRYPT hash longer than 60 characters is rejected the same way. Such entries are reported with a warning when the htpasswd file is read on start (and when it is read again with `htpasswd_cache`). SHA-256/SHA-512 hashes with a salt shorter than 16 characters are now detected instead of treated as plaintext. A plaintext password starting with `$<id>$` or `{<scheme>}` (like `$tr0ng$ecret`) no longer works with `autodetect`: store it hashed or set `htpasswd_encryption = plain`. A hash without such a marker (DES crypt, bare hex digest, hash behind a prefix like `!`) is still compared as plaintext
* Fix: [auth] htpasswd_encryption = autodetect: a login whose BCRYPT or ARGON2 entry was added to a htpasswd file that had no entry of that method when Radicale was started answered HTTP 500, although the required module was installed. Such an entry is now verified without restart
* Fix: [group] htgroup: look up the groups of the authenticated user. The login as sent was used, so with `lc_username`, `uc_username`, `urldecode_username` or `strip_domain` a login that only becomes the user name through that option (e.g. `USER` or `user@domain` for `user`) was looked up in its sent form and did not get the groups of the user. An htgroup file has to list the user name after authentication. This also applies when the authentication backend renames the login (e.g. ldap `ldap_user_attribute`): list the resulting user name, not the login. A user name that contains a space cannot be listed, as members are separated by spaces
* Fix: a base prefix from `X-Script-Name` or `SCRIPT_NAME` that contains `//`, a backslash or a control character is rejected (`400` for the header, `500` for `SCRIPT_NAME`). It was copied into the `Location` of the redirects from `/`, `/.web` and its subpaths, `/.well-known/caldav` and `/.well-known/carddav`, where browsers resolve a value starting with `//` or `/\` as another host. The `[server] script_name` option is not checked
* Improve: LDAP auth: harden auth against ldap_user_attribute attacks
* Add: [auth] `server_timeout`: timeout for connecting to the ldap, imap or oauth2 server and for each wait for its answer, default 30 seconds. These backends used to wait without limit, so a server that accepted the connection and never answered blocked one request thread per login until none was left. A login that runs into the timeout is an error of the backend, not a failed login: it is answered with `500` and logged as `auth/login permanent error of backend`, and is neither cached as failed login nor padded. If the server needs longer than that for one answer, raise the value, or set `0` for the old behaviour. With ldap3, a group search that gets no answer or loses the connection fails the request instead of logging the user in without the groups from that search
* Fix: an item is rejected when a property has a line break that would be stored as it is. vobject escapes a line break in a text property like DESCRIPTION, but not in a property like ATTENDEE, so the rest of such a value became a property or a component of the stored item, for example an RRULE, that none of the checks had seen. The value could get the line break from quoted-printable (`=0D=0A`, `=0A`, `=0D`), or contain a single carriage return, which in the value of a parameter made the stored item unreadable for a `REPORT` with a filter. The same holds for a line break in the name of a component (`BEGIN`, `END`). An item file with a single carriage return in such a place, written by an earlier version or put into the storage folder by other means, is treated as a broken item when it is read again
* Fix: an item is rejected when a component inside it has no name (`BEGIN:` without a value). vobject writes such a component without its BEGIN and END lines, so its properties, for example an RRULE, became properties of the event or contact around it that none of the checks had seen. An item that itself does not start with `BEGIN` (but with `PROFILE` or a property) is rejected as well; it was stored without its BEGIN and END lines and could not be read again. An item file with such a component, put into the storage folder by other means, is treated as a broken item when it is read
* Adjust: minimum vobject version is now 0.9.8
* Improve: storage/hook: placeholder validation
* Fix: reject recurrence rules with INTERVAL <= 0 at PUT and skip their expansion (dateutil issue #1441)

## 3.9.3
* Fix: [rights] from_file: the rights file is read as UTF-8, with or without a BOM, like configuration files. It used to be read with the locale encoding, so on Windows with a legacy code page, or another non-UTF-8 locale, a non-ASCII rule failed to load or silently did not match. A rights file saved in a legacy encoding has to be converted to UTF-8
* Fix: configuration files are read as UTF-8, with or without a BOM. They used to be read with the locale encoding, so on Windows with a legacy code page (cp1252, cp949), or another non-UTF-8 locale, a non-ASCII value failed to load or was decoded to different characters. A configuration file saved in a legacy encoding has to be converted to UTF-8
* Add: [auth] configurable upper and lower bounds for constant execution time padding for failed logins
* Change: dependency PyPI/libpass replaced with PyPI/passlib >= 1.9.6
* Add: [auth] option to limit concurrent authentication backend calls with configurable limits for total active and waiting requests, active checks per login, and wait time
* Change: [auth] when both `cache_logins` and `concurrency_limit_enabled` are enabled, cache hits bypass the limiter and concurrent requests with the same credentials are coordinated so only one calls the backend
* Change: [auth] reimplement cache in class AuthCache using OrderedDict: consistent and more efficient eviction/pruning of expired entries upon each authentication call
* Add: [auth] options `cache_successful_logins_max_count` and `cache_failed_logins_max_count`
* Change: [auth] cache ttl/expiry clock now starts after the authentication call (not before)
* Change: [auth] use process-lifetime random constant secrets.token_urlsafe() instead of time to salt cache digest
* Fix: [auth] cache now honors user name set by LDAP if ldap_user_attribute is set
* Fix: [auth] uses time.monotonic_ns instead of time.time_ns
* Add: create Webcal subscriptions from CalDAV clients such as Apple Calendar
* Add: Apple Contacts can sync its My Card designation over CardDAV
* Doc: Docker Compose example that creates the htpasswd users file from the `RADICALE_USERS` environment variable
* Fix: Docker images include the `oauth2` and `rabbitmq` extras again (`requests` and `pika` are no longer core dependencies since 3.9.1)
* Fix: sharing update rejects a JSON `null` path with `400` and treats JSON `null` properties or actions as a clear. Those values used to crash the request with HTTP 500
* Fix: sharing hide, unhide, enable, and disable report a failed update as `400 Internal Error`. The same failure on update and delete was already `400`, and these actions used to answer `200`
* Fix: a `calendar-query` `REPORT` that matches an item lists that item even when the request has no `DAV:prop`
* Fix: storage skips a socket or other non-file stored under an item name. Opening it used to raise `ENXIO` and the request became HTTP 500
* Fix: `radicale --verify-storage` fails when synchronizing a collection raises `ValueError`. That error used to be ignored, so the check exited 0
* Fix: `radicale --verify-storage` fails when two items in one collection share a UID. It used to log the conflict and still exit 0
* Fix: an empty `PUT` with `Content-Type: text/calendar` is rejected. It used to create a subscribed collection because that tag shares the same media type
* Fix: storage startup does not report 1 ns mtime precision, or recommend the mtime cache, when the probe timestamp does not change
* Fix: hexdump marks a UTF-8 lead byte with its real length. `0xE0` is 3 bytes and `0xC0`–`0xDF` are 2 bytes; bytes from `0xF8` up are not a 3-byte lead
* Adjust: the built-in server logs a warning at startup that it is meant for local testing, not for production (use `[server] type = cheroot` or `hypercorn`)
* Fix: PROPFIND reports a shared principal's own URL, including from its parent
* Fix: a calendar component that is only a recurrence override is reported once
* Fix: proppatch: setting `resourcetype` (e.g. `CS:subscribed`) stored the change but answered `400 Bad Request`
* Fix: [auth] ldap3: do not bind the reader account without TLS if StartTLS fails or is refused by the server
* Fix: [auth] ldap3: an unexpected error while opening the reader connection raises "Unable to read" instead of crashing with an undefined connection
* Fix: [logging] `*_on_notice_condition` with `status`: compare `status OP value` (was `value OP status`, so `>=` behaved like `<=`)
* Fix: [logging] `*_on_notice_condition` with `host` match `excluded` raised an error (undefined variable)
* Add: [hook] itip_owner_map: ordered full-string username regex rules with brace-style capture replacements; escape metacharacters in existing literal keys
* Add: support `MOVE` of calendar and addressbook collections (rename, or move below another principal)
* Add: [hook] itip_owner_reply_to: route ordinary replies to the authenticated actor's explicitly mapped address
* Adjust: [storage] filesystem_fsync option documented and renamed from `_filesystem_fsync` (internal use only so far)
* Performance: storage: add fast path for has_uid in multifilesystem
* Fix: [storage] ignore a damaged item, history, or sync-token cache when unpickling raises KeyError
* Fix: [storage] discover group collections with a posix path so a Windows separator is not rejected as an unsafe name
* Fix: hook: a CANCEL for an event with no SEQUENCE is sent with SEQUENCE:1. Building that message used to fail
* Fix: hook: notify on a whole-collection PUT. The prepared items were consumed while the collection was stored, so the hook never saw them
* Fix: hook: a whole-collection PUT reports a replaced item's previous body as old_content and the uploaded body as content. The filename written for each item was discarded, so every item was reported as new
* Fix: log an HTTP 4xx response at error, except the statuses and methods already logged at notice
* Fix: sharing resolver-by-map skip for existing path
* Feature: sharing: add new option permit_create_map_for_group (default: False) and permissions 'G' and 'g' for fine granular control of share-by-map for groups
* Adjust: sharing/update: change of User is only supported for sharing-by-group, reject change of PathMapped
* Improve: storage/hook: escape all placeholder values with same method
* Fix: PROPPATCH on shared collection with properties overlay is rejected in case mapped collection is not existing
* Improve: apply validate_user_value also for returned username from authentication backend
* Improve: validation of provided CONTENT_LENGTH

## 3.9.2
* Fix: [server] report an inactive SSL protocol before assigning version 0
* Fix: [auth] keep the LDAP server hostname as SNI when a CA file is set
* Fix: propfind CS:getctag: use the sync-token so the value never repeats
* Fix: [auth]: add server hostname as SNI option (ldap3+tls) for proper validation did not strip non-standard port
* Fix: propfind: honor [storage] skip_broken_item=True (uncatched after changes in 3.9.1)
* Fix: report: use [reporting] max_expand_occurrence also for unbounded RRULE enumeration
* Performance: remove not required `_clean_history` in upload
* Performance: guard trace logging with isEnabledFor and use lazy formatting for logger calls

## 3.9.1
* Add: [sharing] permit_create_map = self: permit map-based sharing to self only (e.g. birthday calendar) without sharing with other users
* Add: [rights] permission `S`: permit map-based sharing to self only, whatever permit_create_map is
* Fix: [sharing] owner cannot change the user or the mapped collection of a map-based share if not permitted to create it
* Fix: doc of rights permissions `Mm` and `Tt` in reference config and SHARING.md
* Add: free/busy view returns one VEVENT per busy period (`?view=freebusy`, a token with Actions `view=freebusy`, and the WebUI link). `format=vfreebusy` still returns one VFREEBUSY
* Fix: [sharing] CSV database: improve JSON parser for particular cells
* Add: opt-in iTIP scheduling to email hook
* Change: move `requests` to optional extra `oauth2` for OAuth2 authentication (`pip install radicale[oauth2]`)
* Change: move `pika` to optional extra `rabbitmq` for the RabbitMQ hook (`pip install radicale[rabbitmq]`)
* Add: [server] type: serve with cheroot (HTTP/1.1, keep-alive; `pip install radicale[cheroot]`)
* Fix: [auth]: add server hostname as SNI option (ldap3+tls) for proper validation
* Adjust: CLI option --verify-storage returns now non-zero exit code in case of broken items are found and [storage] skip_broken_item=True
* Fix: storage/hook: escape `$` on all placeholder values received from external
* Fix: auth: reject empty login earlier and empty password on all external verification types
* Improve: auth/ldap: align catch of exceptions of python-ldap with python-ldap3
* Improve: extend USER/PATH blacklist "minimal" with backtick and `$`
* Feature: support zstd compression for responses

## 3.9.0
* Add: [server] type: serve with hypercorn, which additionally speaks HTTP/2 over cleartext (H2C) on the same socket (`pip install radicale[h2]`)
* Adjustment WebUI: show incoming shares as cards
* Fix: typo in /.mobileconfig
* Fix: empty text-match filter no longer fails the REPORT
* Improve: sharing/api: reject unsupported overlay properties depending on collection type and conversion
* Improve: sharing/bday: remove default "(BDAY)" suffix from overlayed "displayname"
* Fix: WebUI/Sharing: property overrides on transformed shares
* Fix: PUT request: accept If-Match: * for an existing item
* Add: new permission 'l' for locking properties by blocking write access to properties (PROPPATCH) and suppressing write-properties (PROPFIND)
* Add: storage-hook supports now placeholder 'actor' (useful for shared collection)
* Fix: REPORT with calendar-data parses every item with vobject just to count VEVENTs (10× slower than needed)
* Fix: Honor zero-offset VALARM triggers in time-range filters
* Fix: time-range filter on VTODO with only CREATED and COMPLETED
* Fix: addressbook-query prop-filter defaults to test="anyof"
* Fix: REPORT expand: non-recurring events with a TZID were time-range filtered by their local time read as UTC
* Fix: sharing: broken support for custom database_path
* Fix: auth/login-cache: add lock around remove expired entry
* Fix: sharing/delete collection: fix uncatched collection URI without trailing '/'
* Fix: auth/sharing+rights: refactoring "user_groups" handling to be thread-safe
* Fix: auth/login-cache: partially missing thread-safety
* Extension: contrib/Apache reference config supports now also HTTP2
* Extension: HTTP version added to request log
* Add: contrib/systemd: default radicale.service unit

## 3.8.3
* Fix: [group] htgroup: fix not working htgroup_cache=True
* Fix: auth: clear rights/user_groups before conditional set depending on group_type/auth_type

## 3.8.2
* Add: tests: sharing API plus CalDAV/CardDAV workflow and corrupt CSV handling (covers #2259)
* Add: tests: mocked LDAP, IMAP, OAuth2 and PAM authentication servers (covers #2259)
* Improve: storage hook: avoid using preexc_fn, use process_group
* Add: sharing/token: plain GET and HEAD serve free/busy when Actions config `view` is `freebusy`
* Add: WebUI read-only free/busy calendar URL under each calendar
* Add: read-only free/busy view via GET ?view=freebusy
* Fix: free-busy REPORT returns one VFREEBUSY with FREEBUSY periods and no event details (RFC 4791)
* Add: rights permission `f` to read free-busy time without event details
* Fix: free-busy REPORT does not expand transparent recurrences
* Fix: sharing/bday-conversion: add proper RRULE and RECURRENCE-ID in case of "age" support is triggered
* Fix: sharing/bday-conversion: do not serve item.vcf in parallel of item.ics
* Fix: sharing/bday-conversion: adjust etag depending on template (item) or content (collection)
* Fix: sharing/propfind: remove unexpected additional shares listed in case of request on collection with HTTP_DEPTH=1
* Add: sharing/bday-conversion: X-RADICALE-NAME to generated bday items
* Fix: sharing/propfind: suppress (resolved) shares having same URI as native ones
* Fix: sharing/mkcol+mkcalendar: detect conflict with existing resolved shares
* Fix: WebUI/sharing: display permissions and share-by-group
* Performance: guard expensive logging with isEnabledFor (where missed)
* Performance: use lazy formatting for logger calls (where missed)
* Fix: delete/sharing: neither allow resolved share nor still mapped collections to be deleted
* Fix: sharing: resolved share resulting in same path as original requested will not have precedence

## 3.8.1
* Add: tests: optional caldav-server-tester based CalDAV compatibility test suite (caldav_compat_tests)
* Fix: sharing/bday-conversion: add missing support for comma separated text components in vcard field N (name)
* Improve: rights/from_file: extend detection of conflicting/unsupported permissions on startup
* Fix: sharing: fix logic of permit/deny permissions for map (mM) and token (tT)
* Add: support for /.mobileconfig for authenticated user
* Fix: WebUI sharing/propatch issue
* Fix: storage/sharing close unguarded os.scandir() iterators

## 3.8.0
* Fix: storage/multifilesystem: depth:1 PROPFIND no longer re-runs the filesystem collision check (path_to_filesystem) for every item in a collection; this made listing large collections O(n^2) on file systems not detected as collision-free
* Improve: storage/multifilesystem: avoid redundant stat() calls per item in get/upload when use_mtime_and_size_for_item_cache is enabled
* Feature: [sharing] add sharing-by-group/realm
* Feature: [group] with type "htgroup", "none", "from_auth" (NEW)
* Extension: [auth] type "pam": set groups of user to be used later
* Adjust: reject usernames starting or ending with "@" or having more than one "@"
* Adjust: reject usernames containing ":" or ","
* Add: [group] group_collections_folder replacing hardcoded "GROUPS"
* Fix: pathutils: detect missing permission to create symbolic link on Microsoft Windows
* Fix: sharing-by-token: requests to dedicated items
* Extension: [hook] add option for "smtp_password_file"

## 3.7.8
* Fix: time-range filter on a VTODO having DTSTART/DUE and also CREATED/COMPLETED used the CREATED->COMPLETED duration instead of the DTSTART->DUE one, so completed tasks were missing from (or wrongly returned by) calendar-query REPORT results
* Fix: sharing/proppatch: reject in case of write-access but 'p' is in permissions
* Fix: sharing/by-map: catch collection path without trailing / (supporting "pimsync")
* Add: [report] max_expand_occurrence option to separate from max_freebusy_occurrence
* Add: [system] max_vevent_rrule_occurrence option to catch DoS by problematic RRULE early enough (workaround for missing protection in current vobject version)

## 3.7.7
* Fix: web plugin helpers httputils.serve_resource/serve_folder ignored their mimetypes and fallback_mimetype parameters and always used the built-in mapping, so custom web plugins could not serve additional file types with a correct Content-Type
* Fix: free-busy REPORT always failed with HTTP 400 ("FREEBUSY occurrences limit of 0 hit") when [reporting] max_freebusy_occurrence is set to 0 (limit disabled), because the limit check did not honor the disabled limit
* Fix: time-range filter treated a VEVENT with a whole-day DURATION (e.g. P1D, P2D) as zero-length (timedelta.seconds instead of total_seconds), so such events were missing from calendar-query REPORT results
* Fix: calendar-data expand (REPORT) left recurrence properties (e.g. RDATE) on the expanded single-occurrence VEVENTs; a single try/except around the sequential delattr() calls stopped at the first absent property (e.g. missing EXDATE), so later ones were never removed
* Fix: text-match filter on a structured property (e.g. vCard N or ADR) crashed with HTTP 500 (AttributeError: 'Name'/'Address' object has no attribute 'lower') because vobject parses these into non-string objects; their text representation is now used
* Fix: sharing bday-to-ICS conversion assigned the empty-FN fallback marker to the {nickname} placeholder instead of {fn}, so a VCARD with an empty FN got its NICKNAME overwritten with "!fn!" in the generated SUMMARY/DESCRIPTION and the {fn} fallback never resolved
* Fix: sharing/delete: add forgotten backmap

## 3.7.6
* Extension: item verification on commandline
* Improve: catch lack of support of PERIOD in vobject <= 0.9.9
* Fix: sharing: backmap of REPORT/PROPPATCH hrefs is now URL-encode-aware (edit of a shared collection failed when the principal contains '@')
* Workaround: remove trailing spaces on TZID and TZNAME appended by buggy Microsoft clients
* Extension: [auth] imap_append_domain option (optional)

## 3.7.5
* Add: [sharing] conversion_bday_summary_template (customize summary)
* Add: [sharing] conversion_bday_description_template (customize description)
* Add: [sharing] conversion_bday_alarm_trigger_template (customize alarms)
* Add: [sharing] conversion_bday_categories (customize)
* Add: [sharing] conversion_bday_age_max (limit in case of "age" placeholder is used which blocks using RRULE)
* Extension: [sharing/bday conversion]: add STATUS + CLASS fields
* Improve: sanitize item align timezone (add/remove) of EXDATE or RDATE with DTSTART
* Fix: sharing: bday conversion backmap on PROPFIND/REPORT if script_name is active (via reverse proxy)

## 3.7.4
* Fix: sharing: PROPFIND returns now empty owner element in case of a mapped share as clients try PROPFIND on this not accessable href
* Improve: sharing: PROPFIND returns also privilege "write" in case "write-content" and "write-properties" is permitted
* Extension: WebUI dark theme with automatic browser/OS color scheme detection
* Fix: WebUI hide copy button in insecure environments
* Improve: WebUI decode URL in text field for better readability
* Fix: sharing: bday conversion hrefs for vCard filenames ending in v/c/f
* Add: [web] prefer_browser_login option

## 3.7.3
* Extension: expose RADICALE:version for authenticated users via PROPFIND
* Fix: sharing: GET request on single item with bday conversion
* Fix: sharing: PROPFIND response on single item with bday conversion
* Fix: sharing: PROPFIND response related to C:supported-calendar-component-set
* Feature: conditional log of request/response header/content by new options *_on_notice_condition
* Fix: user/path validation related to 'unicode-letter'

## 3.7.2
* Fix: broken storage/mtime granularity detection on vfat
* Improve: `path_to_filesystem()` by pre-detection of collision-free file system
* Adjust: MKCOL/MKCALENDAR return now CONFLICT instead of BADREQUEST of file name collision
* Improve: [auth] catch bcrypt>=5.0.0 enforced max password length early and support legacy "passlib" as well as "libpass" (rework 3.6.0, "packaging" not needed anymore)
* Improve: application will stop on startup if TEMP is provided but not existing or not writable
* Extension: tox with new optional test cases to test with LinuxOS vfat, hfsplus, ntfs filesystems
* Adjust: respond with 500 in case principal collection cannot be created (e.g. filesystem issues)
* Improve: sharing supports now unicode
* Add: [server] new options validate_user_value/validate_path_value for ability to block unwanted values (autoenable "strict" on non-unicode filesystem)
* Adjust: several log levels incl. final result depending on status code
* Fix: sharing/csv: quote handling and honor stock encoding
* Extension: sharing: add ICAL:calendar-order to property overlay whitelist
* Extension: extend hook data with 'actor' to keep original 'user' before mapping a share
* Improve: WebUI (general and relating to sharing)

## 3.7.1
* Fix: share address book collection as birthday calendar not working on non-DEBUG level
* Extension: share accept now PATH and USER for matching email addresses as well
* Adjust: replace logging/trace_on_debug by new log level "trace"
* Adjust: sharing/token: adjust default permissions to "rp"
* Fix: sharing/propfind+proppatch: permission check related to properties
* Fix: hook/email: add support for date-only events
* Extension: hook/email: in case of mass-email was enabled but only one attendee fall-back to non-mass-email
* Fix: prevent login variable overwrite during failed cache cleanup
* Fix: performance improvement of `path_to_filesystem()` in 3.7.0 caused unexpected issue in case of softlinks are used
* Fix: sharing/delete: trigger storage hook
* Fix: WebUI generic and related to sharing

## 3.7.0

* Feature: collection sharing by map or token incl. management API and WebUI extension
* Feature: share address book collection as birthday calendar
* Add: [auth] oauth2: allow custom client_id and client_secret (optional)
* Cleanup: deprecate config option 'ldap_use_ssl' for good
* Cleanup: WebUI is now split into smaller javascript files
* Cleanup: WebUI is now fit for strict content security policy
* Cleanup: WebUI: Simplified Caching and Navigation internally
* Cleanup: WebUI: Unified error handling
* Cleanup: Added integration test for verification of end-to-end behavior of WebUI
* Performance: improve `path_to_filesystem()`
* Performance: preload access rights from file
* Add: [server] delay_on_error option
* Add: [logging] limit_content option
* Add: [headers] Content-Security-Policy is now set to be strict on new configs
* Improve: [server] max_resource_size is now also checked on storage discover+get to avoid issues with items stored outside using PUT
* Improve: hook preparation (check whether enabled, early skip if not VCALENDAR)

## 3.6.1

* Fix: MOVE failing with URL-encoded destination header
* Improve: add workaround to remove empty lines in item to avoid reject by vobject parser
* Improve: check/enforce RECURRENCE-ID MUST have the same value type as DTSTART in the recurring component (RFC 5545 3.8.4.4)
* Fix: RECURRENCE-ID comparison on all-day events
* Fix: format_ut problem on 32-bit systems (got lost in between since fixed in 3.5.8)
* Maintain: Refactor Web UI Javascript into separate files
* Maintain: code preparation for upcoming "sharing" extension and optimizations
* Improve: check if hook is enabled before constructing hook notification items
* Fix: skip by early exit email hook if notification item is not a VCALENDAR

## 3.6.0

* Extend: logwatch script
* Extend: [logging] bad_put_request_content: log checksum and hexdump of request on debug level
* Extend: [logging] request_content_on_debug: log checksum of request on debug level
* Extend: add command line option "--verify-item <file>" for dedicated item file analysis
* Extend: PROPFIND response for VADDRESSBOOK with "CR:supported-address-data" and "CS:getctag"
* Extend: conditionally announce vCard 4.0 in case vobject version is >= 1.0.0
* Fix: hook for server-side e-mail notification
* Change: dependency PyPI/passlib (stale since 2020) replaced with PyPI/libpass >= 1.9.3
* Extend: add a check whether bcrypt version is compatible with passlib(libpass) version (requires "packaging")
* Improve: autodetection of hashes in htpasswd (SHA256/SHA512 "rounds" are now supported)

## 3.5.10
* Improve: logging of broken calendar items during PUT
* Add: logging of broken contact items during PUT
* Extend: [auth] imap: add fallback support for LOGIN towards remote IMAP server (replaced in 3.5.0)
* Fix: improper detection of HTTP_X_FORWARDED_PORT on MOVE
* Extend: [logging] with profiling log per request or regular per request method
* Add: [logging] option to log response header on debug loglevel
* Adjust: [logging] header/content debug log intended by space to be skipped by logwatch
* Improve: remove unnecessary open+read for mtime+size cache
* Extend: add selected XML query properties to request result log line for improved timing analysis incl. logwatch support
* Add: [server] max_resource_size option
* Add: support PROPFIND/max-resource-size by max_resource_size (capped to 80% of max_content_length)

## 3.5.9
* Extend: [auth] add support for type http_remote_user
* Extend: logging of invalid sync-token with user, path, remote host and useragent
* Fix: typo related to collection delete hook

## 3.5.8
* Extend: [auth] re-factor & overhaul LDAP authentication, especially for Python's ldap module
* Fix: out-of-range timestamp on 32-bit systems
* Feature: extend logging with response size in bytes and flag served as plain or gzip
* Feature: [storage] strict_preconditions: new config option to enforce strict preconditions check on PUT in case item already exists [RFC6352#9.2]
* Fix: format_ut problem on 32-bit systems
* Doc: Telugu translation

## 3.5.7
* Extend: [auth] dovecot: add support for version >= 2.4
* Fix: report/getetag with enabled expand
* Adjust: use of option [auth] ldap_ignore_attribute_create_modify_timestamp for support of Authentik LDAP server

## 3.5.6
* Fix: broken start when UID does not exist (potential container startup case)
* Improve: user/group retrievement for running service and directories
* Extend/Improve: [auth] ldap: group membership lookup
* Add: [auth] remote_ip_source: set the remote IP source for auth algorithms

## 3.5.5
* Improve: [auth] ldap: do not read server info by bind to avoid needless network traffic
* Fix: [storage] broken support of 'folder_umask'
* Improve: add details about platform and effective user on startup
* Improve: display owner+permissions on directories on startup, extend error message in case of missing permissions
* Feature: add hook for server-side e-mail notification
* Fix: logging ignores not retrievable get_native_id if not supported by OS
* Fix: report with enabled expand honors now provided filter proper
* Improve: add options [logging] trace_on_debug and trace_filter for supporting trace logging
* Fix: catch case where getpwuid is not returning a username
* Fix: add support for query without comp-type
* Fix: expanded event with dates are missing VALUE=DATE
* Add: [hook] dryrun: option to disable real hook action for testing, add tests for email+rabbitmq
* Fix: storage hook path now added to DELETE, MKCOL, MKCALENDAR, MOVE, and PROPPATCH
* Add: storage hook placeholder now supports "request" and "to_path" (MOVE only)
* Improve: catch items having tzinfo only on dtstart or dtend set for whatever reason, overtake tzinfo from the other one
* Improve: conditional log level for base_prefix strip action depending on auth and web type

## 3.5.4
* Improve: item filter enhanced for 3rd level supporting VALARM and honoring TRIGGER (offset or absolute)
* Enhancement: add Caddy config file example (see contrib directory)

## 3.5.3
* Add: [auth] htpasswd: support for Argon2 hashes
* Improve: catch error on calendar collection upload and display problematic item content on debug level
* Add: [auth] urldecode_username: optional decode provided username (e.g. encoded email address)

## 3.5.2
* Adjust: [auth] ldap: use ldap_user_attr either first element of list or directly 
* Fix: use value of property for time range filter
* Add: [auth] ldap: option ldap_security (none, startls, tls) for additional support of STARTTLS, deprecate ldap_use_ssl
* Fix: return 204 instead of 201 in case PUT updates an item
* Extend: log PYTHONPATH on startup if found in environment

## 3.5.1
* Fix: auth/htpasswd related to detection and use of bcrypt
* Add: option [auth] ldap_ignore_attribute_create_modify_timestamp for support of Authentik LDAP server
* Extend: [storage] hook supports now placeholder for "cwd" and "path" (and catches unsupported placeholders)
* Fix: location of lock file for in case of dedicated cache folder is activated
* Extend: log and create base folders if not existing during startup
* Adjust: [auth] ldap: use ldap_user_attr as string

## 3.5.0

* Add: option [auth] type oauth2 by code migration from https://gitlab.mim-libre.fr/alphabet/radicale_oauth/-/blob/dev/oauth2/
* Fix: catch OS errors on PUT MKCOL MKCALENDAR MOVE PROPPATCH (insufficient storage, access denied, internal server error)
* Test: skip bcrypt related tests if module is missing
* Improve: relax mtime check on storage filesystem, change test file location to "collection-root" directory
* Add: option [auth] type pam by code migration from v1, add new option pam_serivce
* Cosmetics: extend list of used modules with their version on startup
* Improve: WebUI
* Add: option [server] script_name for reverse proxy base_prefix handling
* Fix: proper base_prefix stripping if running behind reverse proxy
* Review: Apache reverse proxy config example
* Add: on-the-fly link activation and default content adjustment in case of bundled InfCloud (tested with 0.13.1)
* Adjust: [auth] imap: use AUTHENTICATE PLAIN instead of LOGIN towards remote IMAP server
* Improve: log client IP on SSL error and SSL protocol+cipher if successful
* Improve: catch htpasswd hash verification errors
* Improve: add support for more bcrypt algos on autodetection, extend logging for autodetection fallback to PLAIN in case of hash length is not matching
* Add: warning in case of started standalone and not listen on loopback interface but trusting external authentication
* Adjust: Change default [auth] type from "none" to "denyall" for secure-by-default

## 3.4.1
* Add: option [auth] dovecot_connection_type / dovecot_host / dovecot_port
* Add: option [auth] type imap by code migration from https://github.com/Unrud/RadicaleIMAP/

## 3.4.0
* Add: option [auth] cache_logins/cache_successful_logins_expiry/cache_failed_logins for caching logins
* Improve: [auth] log used hash method and result on debug for htpasswd authentication
* Improve: [auth] htpasswd file now read and verified on start
* Add: option [auth] htpasswd_cache to automatic re-read triggered on change (mtime or size) instead reading on each request
* Improve: [auth] htpasswd: module 'bcrypt' is no longer mandatory in case digest method not used in file
* Improve: [auth] successful/failed login logs now type and whether result was taken from cache
* Improve: [auth] constant execution time for failed logins independent of external backend or by htpasswd used digest method
* Drop: support for Python 3.8
* Add: option [auth] ldap_user_attribute
* Add: option [auth] ldap_groups_attribute as a more flexible replacement of removed ldap_load_groups

## 3.3.3
* Add: display mtime_ns precision of storage folder with condition warning if too less
* Improve: disable fsync during storage verification
* Improve: suppress duplicate log lines on startup
* Contrib: logwatch config and script
* Improve: log precondition result on PUT request

## 3.3.2
* Fix: debug logging in rights/from_file
* Add: option [storage] use_cache_subfolder_for_item for storing 'item' cache outside collection-root
* Fix: ignore empty RRULESET in item
* Add: option [storage] filesystem_cache_folder for defining location of cache outside collection-root
* Add: option [storage] use_cache_subfolder_for_history for storing 'history' cache outside collection-root
* Add: option [storage] use_cache_subfolder_for_synctoken for storing 'sync-token' cache outside collection-root
* Add: option [storage] folder_umask for configuration of umask (overwrite system-default)
* Fix: also remove 'item' from cache on delete
* Improve: avoid automatically invalid cache on upgrade in case no change on cache structure
* Improve: log important module versions on startup
* Improve: auth.ldap config shown on startup, terminate in case no password is supplied for bind user
* Add: option [auth] uc_username for uppercase conversion (similar to existing lc_username)
* Add: option [logging] storage_cache_action_on_debug for conditional logging
* Fix: set PRODID on collection upload (instead of vobject is inserting default one)
* Add: option [storage] use_mtime_and_size_for_item_cache for changing cache lookup from SHA256 to mtime_ns + size
* Fix: buggy cache file content creation on collection upload

## 3.3.1

* Add: option [auth] type=dovecot
* Enhancement: log content in case of multiple main components error
* Fix: expand does not take timezones into account 
* Fix: expand does not support overridden recurring events
* Fix: expand does not honor start and end times
* Add: option [server] protocol + ciphersuite for optional restrictions on SSL socket
* Enhancement: [storage] hook documentation, logging, error behavior (no longer throwing an exception)

## 3.3.0

* Adjust: option [auth] htpasswd_encryption change default from "md5" to "autodetect"
* Add: option [auth] type=ldap with (group) rights management via LDAP/LDAPS
* Enhancement: permit_delete_collection can be now controlled also per collection by rights 'D' or 'd'
* Add: option [rights] permit_overwrite_collection (default=True) which can be also controlled per collection by rights 'O' or 'o'
* Fix: only expand VEVENT on REPORT request containing 'expand'
* Adjust: switch from setup.py to pyproject.toml (but keep files for legacy packaging)
* Adjust: 'rights' file is now read only during startup
* Cleanup: Python 3.7 leftovers

## 3.2.3
* Add: support for Python 3.13
* Fix: Using icalendar's tzinfo on created datetime to fix issue with icalendar
* Fix: typos in code
* Enhancement: Added free-busy report
* Enhancement: Added 'max_freebusy_occurrences` setting to avoid potential DoS on reports
* Enhancement: remove unexpected control codes from uploaded items
* Enhancement: add 'strip_domain' setting for username handling
* Enhancement: add option to toggle debug log of rights rule with doesn't match
* Drop: remove unused requirement "typeguard"
* Improve: Refactored some date parsing code

## 3.2.2
* Enhancement: add support for auth.type=denyall (will be default for security reasons in upcoming releases)
* Enhancement: display warning in case only default config is active
* Enhancement: display warning in case no user authentication is active
* Enhancement: add option to skip broken item to avoid triggering exception (default: enabled)
* Enhancement: add support for predefined collections for new users
* Enhancement: add options to enable several parts in debug log like backtrace, request_header, request_content, response_content (default: disabled)
* Enhancement: rights/from_file: display resulting permission of a match in debug log
* Enhancement: add Apache config file example (see contrib directory)
* Fix: "verify-collection" skips non-collection directories, logging improved

## 3.2.1

* Enhancement: add option for logging bad PUT request content
* Enhancement: extend logging with step where bad PUT request failed
* Fix: support for recurrence "full day"
* Fix: list of web_files related to HTML pages
* Test: update/adjustments for workflows (pytest>=7, typeguard<4.3)

## 3.2.0

* Enhancement: add hook support for event changes+deletion hooks (initial support: "rabbitmq")
* Dependency: pika >= 1.1.0
* Enhancement: add support for webcal subscriptions
* Enhancement: major update of WebUI (design+features)
* Adjust: change default loglevel to "info"
* Enhancement: support "expand-property" on REPORT request
* Drop: support for Python 3.7 (EOSL, can't be tested anymore)
* Fix: allow quoted-printable encoding for vObjects

## 3.1.9

* Add: support for Python 3.11 + 3.12
* Drop: support for Python 3.6
* Fix: MOVE in case listen on non-standard ports or behind reverse proxy
* Fix: stricter requirements of Python 3.11
* Fix: HTML pages
* Fix: Main Component is missing when only recurrence id exists
* Fix: passlib don't support bcrypt>=4.1
* Fix: web login now proper encodes passwords containing %XX (hexdigits)
* Enhancement: user-selectable log formats
* Enhancement: autodetect logging to systemd journal
* Enhancement: test code
* Enhancement: option for global permit to delete collection
* Enhancement: auth type 'htpasswd' supports now 'htpasswd_encryption' sha256/sha512 and "autodetect" for smooth transition
* Improve: Dockerfiles
* Improve: server socket listen code + address format in log
* Update: documentations + examples
* Dependency: limit typegard version < 3
* General: code cosmetics

## 3.1.8

* Fix setuptools requirement if installing wheel
* Tests: Switch from `python setup.py test` to `tox`
* Small changes to build system configuration and tests

## 3.1.7

* Fix random href fallback

## 3.1.6

* Ignore `Not a directory` error for optional config paths
* Fix upload of whole address book/calendar with UIDs that collide on
  case-insensitive filesystem
* Remove runtime dependency on setuptools for Python>=3.9
* Windows: Block ADS paths

## 3.1.5

* Ignore configuration file if access is denied
* Use F_FULLFSYNC with PyPy on MacOS
* Fallback if F_FULLFSYNC is not supported by the filesystem

## 3.1.4

* Fallback if RENAME_EXCHANGE is not supported by the filesystem
* Assume POSIX compatibility if `sys.platform` is not `win32`

## 3.1.3

* Redirect '…/.well-known/caldav' and '…/.well-known/carddav' to base prefix
* Warning instead of error when base prefix ends with '/'

## 3.1.2

* Verify that base prefix starts with '/' but doesn't end with '/'
* Improve base prefix log message
* Never send body for HEAD requests (again)

## 3.1.1

* Workaround for contact photo bug in InfCloud
* Redirect GET and HEAD requests under `/.web` to sanitized path
* Set `Content-Length` header for HEAD requests
* Never send body for HEAD requests
* Improve error messages for `from_file` rights backend
* Don't sanitize WSGI script name

## 3.1.0

* Single `<D:propstat>` element in PROPPATCH response
* Allow multiple `<D:set>` and `<D:remove>` elements
* Improve log messages
* Fix date filter
* Improve sanitization of collection properties
* Cancel mkcalendar request on error
* Use **renameat2** on Linux for atomic overwriting of collections
* Command Line Parser
  * Disallow abbreviated arguments
  * Support backend specific options and HTTP headers
  * Optional argument for boolean options
  * Load no config file for `--config` without argument
* Allow float for server->timeout setting
* Fix **is-not-defined** filter in **addressbook-query** report
* Add python type hints
* Add **multifilesystem_nolock** storage
* Add support for Python 3.9 and 3.10
* Drop support for Python 3.5
* Fix compatibility with Evolution (Exceptions from recurrence rules)

## 3.0.6

* Allow web plugins to handle POST requests

## 3.0.5

* Start storage hook in own process group
* Kill storage hook on error or exit
* Try to kill child processes of storage hook
* Internal Server: Exit immediately when signal is received
  (do not wait for clients or storage hook to finish)

## 3.0.4

* Fix internal server on FreeBSD

## 3.0.3

* Fix internal server on OpenBSD

## 3.0.2

* Use 403 response for supported-report and valid-sync-token errors
* Internal server: Handle missing IPv6 support

## 3.0.1

* Fix XML error messages

## 3.0.0

This release is incompatible with previous releases.
See the upgrade checklist below.

* Parallel write requests
* Support PyPy
* Protect against XML denial-of-service attacks
* Check for duplicated UIDs in calendars/address books
* Only add missing UIDs for uploaded whole calendars/address books
* Switch from md5 to sha256 for UIDs and tokens
* Code cleanup:
  * All plugin interfaces were simplified and are incompatible with
    old plugins
  * Major refactor
  * Never sanitize paths multiple times (check if they are sanitized)
* Config
  * Multiple configuration files separated by `:` (resp. `;`
    on Windows)
  * Optional configuration files by prepending file path with `?`
  * Check validity of every configuration file and command line
    arguments separately
    * Report the source of invalid configuration parameters in
      error messages
  * Code cleanup:
    * Store configuration as parsed values
    * Use Schema that describes configuration and allow plugins to apply
      their own schemas
    * Mark internal settings with `_`
* Internal server
  * Bind to IPv4 and IPv6 address, when both are available for hostname
  * Set default address to `localhost:5232`
  * Remove settings for SSL ciphers and protocol versions (enforce safe
    defaults instead)
  * Remove settings for file locking because they are of little use
  * Remove daemonization (should be handled by service managers)
* Logging
  * Replace complex Python logger configuration with simple
    `logging.level` setting
  * Write PID and `threadName` instead of cryptic id's in log messages
  * Use `wsgi.errors` for logging (as required by the WSGI spec)
  * Code cleanup:
    * Don't pass logger object around (use `logging.getLogger()`
      instead)
* Auth
  * Use `md5` as default for `htpasswd_encryption` setting
  * Move setting `realm` from section `server` to `auth`
* Rights
  * Use permissions `RW` for non-leaf collections and `rw` for
    address books/calendars
  * New permission `i` that only allows access with HTTP method GET
    (CalDAV/CardDAV is susceptible to expensive search requests)
* Web
  * Add upload dialog for calendars/address books from file
  * Show startup loading message
  * Show warning if JavaScript is disabled
  * Pass HTML Validator
* Storage
  * Check for missing UIDs in items
  * Check for child collections in address books and calendars
  * Code cleanup:
    * Split BaseCollection in BaseStorage and BaseCollection

## Upgrade checklist

* Config
  * Some settings were removed
  * The default of `auth.htpasswd_encryption` changed to `md5`
  * The setting `server.realm` moved to `auth.realm`
  * The setting `logging.debug` was replaced by `logging.level`
  * The format of the `rights.file` configuration file changed:
    * Permission `r` replaced by `Rr`
    * Permission `w` replaced by `Ww`
    * New permission `i` added as subset of `r`
    * Replaced variable `%(login)s` by `{user}`
    * Removed variable `%(path)s`
    * `{` must be escaped as `{{` and `}` as `}}` in regexes
* File system storage
  * The storage format is compatible with Radicale 2.x.x
  * Run `radicale --verify-storage` to check for errors
* Custom plugins:
  * `auth` and `web` plugins require minor adjustments
  * `rights` plugins must be adapted to the new permission model
  * `storage` plugins require major changes

## 2.1.10 - Wild Radish

This release is compatible with version 2.0.0.

* Update required versions for dependencies
* Get `RADICALE_CONFIG` from WSGI environ
* Improve HTTP status codes
* Fix race condition in storage lock creation
* Raise default limits for content length and timeout
* Log output from hook

## 2.1.9 - Wild Radish

This release is compatible with version 2.0.0.

* Specify versions for dependencies
* Move WSGI initialization into module
* Check if `REPORT` method is actually supported
* Include `rights` file in source distribution
* Specify `md5` and `bcrypt` as extras
* Improve logging messages
* Windows: Fix crash when item path is a directory

## 2.1.8 - Wild Radish

This release is compatible with version 2.0.0.

* Flush files before fsync'ing

## 2.1.7 - Wild Radish

This release is compatible with version 2.0.0.

* Don't print warning when cache format changes
* Add documentation for `BaseAuth`
* Add `is_authenticated2(login, user, password)` to `BaseAuth`
* Fix names of custom properties in PROPFIND requests with
  `D:propname` or `D:allprop`
* Return all properties in PROPFIND requests with `D:propname` or
  `D:allprop`
* Allow `D:displayname` property on all collections
* Answer with `D:unauthenticated` for `D:current-user-principal` property
  when not logged in
* Remove non-existing `ICAL:calendar-color` and `C:calendar-timezone`
  properties from PROPFIND requests with `D:propname` or `D:allprop`
* Add `D:owner` property to calendar and address book objects
* Remove `D:getetag` and `D:getlastmodified` properties from regular
  collections

## 2.1.6 - Wild Radish

This release is compatible with version 2.0.0.

* Fix content-type of VLIST
* Specify correct COMPONENT in content-type of VCALENDAR
* Cache COMPONENT of calendar objects (improves speed with some clients)
* Stricter parsing of filters
* Improve support for CardDAV filter
* Fix some smaller bugs in CalDAV filter
* Add X-WR-CALNAME and X-WR-CALDESC to calendars downloaded via HTTP/WebDAV
* Use X-WR-CALNAME and X-WR-CALDESC from calendars published via WebDAV

## 2.1.5 - Wild Radish

This release is compatible with version 2.0.0.

* Add `--verify-storage` command-line argument
* Allow comments in the htpasswd file
* Don't strip whitespaces from user names and passwords in the htpasswd file
* Remove cookies from logging output
* Allow uploads of whole collections with many components
* Show warning message if server.timeout is used with Python < 3.5.2

## 2.1.4 - Wild Radish

This release is compatible with version 2.0.0.

* Fix incorrect time range matching and calculation for some edge-cases with
  rescheduled recurrences
* Fix owner property

## 2.1.3 - Wild Radish

This release is compatible with version 2.0.0.

* Enable timeout for SSL handshakes and move them out of the main thread
* Create cache entries during upload of items
* Stop built-in server on Windows when Ctrl+C is pressed
* Prevent slow down when multiple requests hit a collection during cache warm-up

## 2.1.2 - Wild Radish

This release is compatible with version 2.0.0.

* Remove workarounds for bugs in VObject < 0.9.5
* Error checking of collection tags and associated components
* Improve error checking of uploaded collections and components
* Don't delete empty collection properties implicitly
* Improve logging of VObject serialization

## 2.1.1 - Wild Radish Again

This release is compatible with version 2.0.0.

* Add missing UIDs instead of failing
* Improve error checking of calendar and address book objects
* Fix upload of whole address books

## 2.1.0 - Wild Radish

This release is compatible with version 2.0.0.

* Built-in web interface for creating and managing address books and calendars
  * can be extended with web plugins
* Much faster storage backend
* Significant reduction in memory usage
* Improved logging
  * Include paths (of invalid items / requests) in log messages
  * Include configuration values causing problems in log messages
  * Log warning message for invalid requests by clients
  * Log error message for invalid files in the storage backend
  * No stack traces unless debugging is enabled
* Time range filter also regards overwritten recurrences
* Items that couldn't be filtered because of bugs in VObject are always
  returned (and a warning message is logged)
* Basic error checking of configuration files
* File system locking isn't disabled implicitly anymore, instead a new
  configuration option gets introduced
* The permissions of the lock file are not changed anymore
* Support for sync-token
* Support for client-side SSL certificates
* Rights plugins can decide if access to an item is granted explicitly
  * Respond with 403 instead of 404 for principal collections of non-existing
    users when `owner_only` plugin is used (information leakage)
* Authentication plugins can provide the login and password from the
  environment
  * new `remote_user` plugin, that gets the login from the `REMOTE_USER`
    environment variable (for WSGI server)
  * new `http_x_remote_user` plugin, that gets the login from the
    `X-Remote-User` HTTP header (for reverse proxies)

## 2.0.0 - Little Big Radish

This feature is not compatible with the 1.x.x versions. Follow our
[migration guide](https://radicale.org/2.1.html#documentation/migration-from-1xx-to-2xx)
if you want to switch from 1.x.x to 2.0.0.

* Support Python 3.3+ only, Python 2 is not supported anymore
* Keep only one simple filesystem-based storage system
* Remove built-in Git support
* Remove built-in authentication modules
* Keep the WSGI interface, use Python HTTP server by default
* Use a real iCal parser, rely on the "vobject" external module
* Add a solid calendar discovery
* Respect the difference between "files" and "folders", don't rely on slashes
* Remove the calendar creation with GET requests
* Be stateless
* Use a file locker
* Add threading
* Get atomic writes
* Support new filters
* Support read-only permissions
* Allow External plugins for authentication, rights management, storage and
  version control

## 1.1.4 - Fifth Law of Nature

* Use `shutil.move` for `--export-storage`

## 1.1.3 - Fourth Law of Nature

* Add a `--export-storage=FOLDER` command-line argument (by Unrud, see #606)

## 1.1.2 - Third Law of Nature

* **Security fix**: Add a random timer to avoid timing oracles and simple
  bruteforce attacks when using the htpasswd authentication method.
* Various minor fixes.

## 1.1.1 - Second Law of Nature

* Fix the owner_write rights rule

## 1.1 - Law of Nature

One feature in this release is **not backward compatible**:

* Use the first matching section for rights (inspired from daald)

Now, the first section matching the path and current user in your custom rights
file is used. In the previous versions, the most permissive rights of all the
matching sections were applied. This new behaviour gives a simple way to make
specific rules at the top of the file independent from the generic ones.

Many **improvements in this release are related to security**, you should
upgrade Radicale as soon as possible:

* Improve the regex used for well-known URIs (by Unrud)
* Prevent regex injection in rights management (by Unrud)
* Prevent crafted HTTP request from calling arbitrary functions (by Unrud)
* Improve URI sanitation and conversion to filesystem path (by Unrud)
* Decouple the daemon from its parent environment (by Unrud)

Some bugs have been fixed and little enhancements have been added:

* Assign new items to correct key (by Unrud)
* Avoid race condition in PID file creation (by Unrud)
* Improve the docker version (by cdpb)
* Encode message and committer for git commits
* Test with Python 3.5

## 1.0.1 - Sunflower Again

* Update the version because of a **stupid** "feature"™ of PyPI

## 1.0 - Sunflower

* Enhanced performances (by Mathieu Dupuy)
* Add MD5-APR1 and BCRYPT for htpasswd-based authentication (by Jan-Philip Gehrcke)
* Use PAM service (by Stephen Paul Weber)
* Don't discard PROPPATCH on empty collections (by Markus Unterwaditzer)
* Write the path of the collection in the git message (by Matthew Monaco)
* Tests launched on Travis

## 0.10 - Lovely Endless Grass

* Support well-known URLs (by Mathieu Dupuy)
* Fix collection discovery (by Markus Unterwaditzer)
* Reload logger config on SIGHUP (by Élie Bouttier)
* Remove props files when deleting a collection (by Vincent Untz)
* Support salted SHA1 passwords (by Marc Kleine-Budde)
* Don't spam the logs about non-SSL IMAP connections to localhost (by Giel van Schijndel)

## 0.9 - Rivers

* Custom handlers for auth, storage and rights (by Sergey Fursov)
* 1-file-per-event storage (by Jean-Marc Martins)
* Git support for filesystem storages (by Jean-Marc Martins)
* DB storage working with PostgreSQL, MariaDB and SQLite (by Jean-Marc Martins)
* Clean rights manager based on regular expressions (by Sweil)
* Support of contacts for Apple's clients
* Support colors (by Jochen Sprickerhof)
* Decode URLs in XML (by Jean-Marc Martins)
* Fix PAM authentication (by Stepan Henek)
* Use consistent etags (by 9m66p93w)
* Use consistent sorting order (by Daniel Danner)
* Return 401 on unauthorized DELETE requests (by Eduard Braun)
* Move pid file creation in child process (by Mathieu Dupuy)
* Allow requests without base_prefix (by jheidemann)

## 0.8 - Rainbow

* New authentication and rights management modules (by Matthias Jordan)
* Experimental database storage
* Command-line option for custom configuration file (by Mark Adams)
* Root URL not at the root of a domain (by Clint Adams, Fabrice Bellet, Vincent Untz)
* Improved support for iCal, CalDAVSync, CardDAVSync, CalDavZAP and CardDavMATE
* Empty PROPFIND requests handled (by Christoph Polcin)
* Colon allowed in passwords
* Configurable realm message

## 0.7.1 - Waterfalls

* Many address books fixes
* New IMAP ACL (by Daniel Aleksandersen)
* PAM ACL fixed (by Daniel Aleksandersen)
* Courier ACL fixed (by Benjamin Frank)
* Always set display name to collections (by Oskari Timperi)
* Various DELETE responses fixed

## 0.7 - Eternal Sunshine

* Repeating events
* Collection deletion
* Courier and PAM authentication methods
* CardDAV support
* Custom LDAP filters supported

## 0.6.4 - Tulips

* Fix the installation with Python 3.1

## 0.6.3 - Red Roses

* MOVE requests fixed
* Faster REPORT answers
* Executable script moved into the package

## 0.6.2 - Seeds

* iPhone and iPad support fixed
* Backslashes replaced by slashes in PROPFIND answers on Windows
* PyPI archive set as default download URL

## 0.6.1 - Growing Up

* Example files included in the tarball
* htpasswd support fixed
* Redirection loop bug fixed
* Testing message on GET requests

## 0.6 - Sapling

* WSGI support
* IPv6 support
* Smart, verbose and configurable logs
* Apple iCal 4 and iPhone support (by Łukasz Langa)
* KDE KOrganizer support
* LDAP auth backend (by Corentin Le Bail)
* Public and private calendars (by René Neumann)
* PID file
* MOVE requests management
* Journal entries support
* Drop Python 2.5 support

## 0.5 - Historical Artifacts

* Calendar depth
* MacOS and Windows support
* HEAD requests management
* htpasswd user from calendar path

## 0.4 - Hot Days Back

* Personal calendars
* Last-Modified HTTP header
* `no-ssl` and `foreground` options
* Default configuration file

## 0.3 - Dancing Flowers

* Evolution support
* Version management

## 0.2 - Snowflakes

* Sunbird pre-1.0 support
* SSL connection
* Htpasswd authentication
* Daemon mode
* User configuration
* Twisted dependency removed
* Python 3 support
* Real URLs for PUT and DELETE
* Concurrent modification reported to users
* Many bugs fixed (by Roger Wenham)

## 0.1 - Crazy Vegetables

* First release
* Lightning/Sunbird 0.9 compatibility
* Easy installer
