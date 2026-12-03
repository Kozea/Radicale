# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2026 Peter Neutron <60703175+peterneutron@users.noreply.github.com>
#
# This library is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This library is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Radicale.  If not, see <http://www.gnu.org/licenses/>.

"""Apple Contacts My Card compatibility."""

from pathlib import Path

import pytest

from radicale.tests import BaseTest

NS = 'xmlns:D="DAV:" xmlns:CS="http://calendarserver.org/ns/" xmlns:CR="urn:ietf:params:xml:ns:carddav"'
HOME = '/alice/'
BOOK = HOME + 'book/'
CARD = BOOK + 'a b#x.vcf'
ENCODED = '/dav/alice/book/a%20b%23x.vcf'
VCARD = 'BEGIN:VCARD\r\nVERSION:3.0\r\nUID:test-fixture\r\nN:Fixture;Test;;;\r\nFN:Test Fixture\r\nEND:VCARD\r\n'


class TestMeCard(BaseTest):
    def setup_method(self):
        super().setup_method()
        passwd = Path(self.colpath, 'fixture-passwd')
        passwd.write_text('alice:fixture\nbob:fixture\n', encoding='utf-8')
        self.configure({'auth': {'type': 'htpasswd', 'htpasswd_filename': str(passwd),
                                 'htpasswd_encryption': 'plain', 'delay': '0'},
                        'rights': {'type': 'owner_only'}, 'server': {'delay_on_error': '0'}})
        for user in ('alice', 'bob'):
            home = '/' + user + '/'
            self.request('PROPFIND', home, login=user + ':fixture', check=207)
            self.request(
                'MKCOL', home + 'book/',
                f'<D:mkcol {NS}><D:set><D:prop><D:resourcetype><D:collection/>'
                '<CR:addressbook/></D:resourcetype></D:prop></D:set></D:mkcol>',
                login=user + ':fixture', check=201)
            target = CARD if user == 'alice' else home + 'book/card.vcf'
            self.request('PUT', target, VCARD, login=user + ':fixture', check=201,
                         content_type='text/vcard')

    def update(self, inner, *, path=HOME, check=207, op='set'):
        return self.request(
            'PROPPATCH', path,
            f'<D:propertyupdate {NS}><D:{op}><D:prop>{inner}</D:prop></D:{op}></D:propertyupdate>',
            login='alice:fixture', SCRIPT_NAME='/dav', check=check)

    def find(self, *, path=HOME, login='alice:fixture', check=207):
        result = self.request(
            'PROPFIND', path,
            f'<D:propfind {NS}><D:prop><CS:me-card/></D:prop></D:propfind>',
            login=login, SCRIPT_NAME='/dav', HTTP_DEPTH='0', check=check)
        if check == 207:
            [props] = list(self.parse_responses(result[2]).values())
            return props['CS:me-card']

    def test_apple_set_read_refresh_clear_and_etag(self):
        assert self.find()[0] == 404
        previous = self.request('GET', CARD, login='alice:fixture', check=200)[1]['ETag']
        self.update(f'<CS:me-card><D:href>{ENCODED}</D:href></CS:me-card>')
        self.configure({})
        status, value = self.find()
        assert status == 200 and value.text is None
        assert value.findtext('{DAV:}href') == ENCODED
        assert self.find(path=BOOK)[0] == 404
        self.find(login='bob:fixture', check=403)
        assert self.find(path='/bob/', login='bob:fixture')[0] == 404
        assert self.request('GET', CARD, login='alice:fixture', check=200)[1]['ETag'] == previous
        self.request('PUT', CARD, VCARD.replace('Test Fixture', 'Edited Fixture'),
                     login='alice:fixture', content_type='text/vcard', check=204)
        assert self.find()[1].findtext('{DAV:}href') == ENCODED
        self.update('<CS:me-card><D:href/></CS:me-card>')
        assert self.find()[0] == 404
        self.update(f'<CS:me-card><D:href>{ENCODED}</D:href></CS:me-card>')
        self.update('<CS:me-card><D:href> </D:href></CS:me-card>', check=400)
        self.update('<CS:me-card><D:href/></CS:me-card>', op='remove', check=400)
        assert self.find()[1].findtext('{DAV:}href') == ENCODED
        self.update('<CS:me-card/>', op='remove')
        assert self.find()[0] == 404

    @pytest.mark.parametrize('href, code', [
        ('https://example.invalid/dav/alice/book/card.vcf', 400),
        ('//example.invalid/dav/alice/book/card.vcf', 400),
        ('/davx/alice/book/card.vcf', 400),
        ('/dav/alice/book/a%2Fb.vcf', 400),
        ('/dav/alice/book/card.vcf?extra=1', 400),
        ('/dav/alice/book/a%GG.vcf', 400),
        ('/dav/alice/book/%2E%2E/card.vcf', 403),
        ('/dav/bob/book/card.vcf', 403),
        ('/dav/alice/book/', 403),
        ('/dav/alice/book/missing.vcf', 403),
    ])
    def test_reject_bad_target_atomically(self, href, code):
        self.update(f'<CS:me-card><D:href>{ENCODED}</D:href></CS:me-card>')
        self.update(f'<D:displayname>Rejected</D:displayname><CS:me-card><D:href>{href}</D:href></CS:me-card>', check=code)
        assert self.find()[1].findtext('{DAV:}href') == ENCODED
        _, _, response = self.request(
            'PROPFIND', HOME,
            f'<D:propfind {NS}><D:prop><D:displayname/></D:prop></D:propfind>',
            login='alice:fixture', SCRIPT_NAME='/dav', HTTP_DEPTH='0', check=207)
        [props] = list(self.parse_responses(response).values())
        assert props['D:displayname'][0] == 404

    def test_reject_malformed_or_misplaced_property(self):
        self.update('<CS:me-card/>', check=400)
        self.update(f'<CS:me-card><D:href>{ENCODED}</D:href><D:href/></CS:me-card>', check=400)
        self.update(f'<CS:me-card><D:href>{ENCODED}</D:href></CS:me-card>', path=BOOK, check=403)
        assert self.find()[0] == 404

    def test_deleted_target_is_absent(self):
        self.update(f'<CS:me-card><D:href>{ENCODED}</D:href></CS:me-card>')
        self.request('DELETE', CARD, login='alice:fixture', check=200)
        assert self.find()[0] == 404
        self.request('PUT', CARD, VCARD.replace('test-fixture', 'replacement'),
                     login='alice:fixture', content_type='text/vcard', check=201)
        assert self.find()[0] == 404

    def test_legacy_text_and_duplicate_updates_are_not_designations(self):
        metadata = Path(self.colpath, 'collection-root', 'alice', '.Radicale.props')
        metadata.write_text('{"CS:me-card": "v1:/alice/book/a b#x.vcf\\ntest-fixture"}', encoding='utf-8')
        self.configure({})
        assert self.find()[0] == 404
        value = f'<CS:me-card><D:href>{ENCODED}</D:href></CS:me-card>'
        self.update(value + '<CS:me-card><D:href/></CS:me-card>', check=400)
        assert self.find()[0] == 404
        self.update(value)
        assert self.find()[1].findtext('{DAV:}href') == ENCODED
        self.update('<R:me-card-v1 xmlns:R="http://radicale.org/ns/"/>', op='remove', check=400)
        assert self.find()[1].findtext('{DAV:}href') == ENCODED

    def test_property_is_private_even_with_permissive_collection_rights(self):
        self.update(f'<CS:me-card><D:href>{ENCODED}</D:href></CS:me-card>')
        self.configure({'rights': {'type': 'authenticated'}})
        assert self.find(login='bob:fixture')[0] == 404
        for selection in ('D:allprop', 'D:propname'):
            _, _, response = self.request(
                'PROPFIND', HOME,
                f'<D:propfind {NS}><{selection}/></D:propfind>',
                login='bob:fixture', HTTP_DEPTH='0', check=207)
            [props] = list(self.parse_responses(response).values())
            assert 'CS:me-card' not in props
        self.update('<CS:me-card><D:href/></CS:me-card>', path='/bob/', check=403)
        assert self.find()[1].findtext('{DAV:}href') == ENCODED

    def test_me_card_cannot_be_seeded_as_a_collection_creation_property(self):
        self.request(
            'MKCOL', '/alice/otherbook/', f'''<D:mkcol {NS}><D:set><D:prop>
<D:resourcetype><D:collection/><CR:addressbook/></D:resourcetype>
<CS:me-card><D:href>{ENCODED}</D:href></CS:me-card></D:prop></D:set></D:mkcol>''',
            login='alice:fixture', check=400)
        self.find(path='/alice/otherbook/', check=404)
        assert self.find()[0] == 404

    def test_owner_can_discover_my_card_on_its_home_response(self):
        self.update(f'<CS:me-card><D:href>{ENCODED}</D:href></CS:me-card>')
        requested = f'<D:propfind {NS}><D:prop><CS:me-card/></D:prop></D:propfind>'
        status, responses = self.propfind('/', requested, HTTP_DEPTH='1',
                                          SCRIPT_NAME='/dav', login='alice:fixture')
        assert status == 207
        assert responses['/dav/alice/']['CS:me-card'][1].findtext('{DAV:}href') == ENCODED
        propnames = f'<D:propfind {NS}><D:propname/></D:propfind>'
        status, responses = self.propfind(HOME, propnames, HTTP_DEPTH='0', login='alice:fixture')
        assert status == 207
        assert responses[HOME]['CS:me-card'][0] == 200
