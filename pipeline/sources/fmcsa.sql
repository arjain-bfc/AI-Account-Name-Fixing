-- FMCSA motor-carrier census (data/sources/fmcsa_carriers.csv, from get_data/fmcsa_download.py). One record per USDOT number.
-- Raw values only: the library step (normalize.py) turns them into search keys.
CREATE OR REPLACE TEMP VIEW s AS
SELECT * FROM read_csv('{DATA}/sources/fmcsa_carriers.csv', all_varchar = true);

-- the record: name, status, physical address, and what the carrier's own filing says about it
INSERT INTO rec (source, rec_id, name, status, street, city, state, zip5, reference, detail)
SELECT DISTINCT ON (dot_number) 'FMCSA', dot_number, legal_name,
       CASE status_code WHEN 'A' THEN 'active' ELSE 'inactive' END, phy_street, phy_city, phy_state, zip5(phy_zip),
       'USDOT ' || dot_number,
       concat_ws(' | ', 'entity type: ' || lower(nullif(trim(business_org_desc), '')),
                       'last filing update: ' || strftime(try_strptime(nullif(trim(mcs150_date), ''), '%Y%m%d'), '%Y-%m-%d'),
                       'first registered: ' || strftime(try_strptime(nullif(trim(add_date), ''), '%Y%m%d'), '%Y-%m-%d'),
                       'mailing address: ' || CASE WHEN upper(trim(carrier_mailing_street)) <> upper(trim(coalesce(phy_street, '')))
                           THEN carrier_mailing_street || ', ' || carrier_mailing_city || ', ' || carrier_mailing_state || ' ' || zip5(carrier_mailing_zip) END)
FROM s;

INSERT INTO nm SELECT DISTINCT 'FMCSA', dot_number, n, t FROM s,
    (VALUES (legal_name, 'legal'), (dba_name, 'dba')) v(n, t) WHERE n IS NOT NULL;

-- every value an account can be tied by
INSERT INTO kraw SELECT DISTINCT 'FMCSA', dot_number, key_type, raw, coalesce(extra, ''), role, shown FROM (
    SELECT dot_number, 'phone' key_type, phone raw, NULL extra, 'main phone' role, phone shown FROM s
    UNION ALL SELECT dot_number, 'phone', cell_phone, NULL, 'cell phone', cell_phone FROM s
    UNION ALL SELECT dot_number, 'phone', fax, NULL, 'fax', fax FROM s
    UNION ALL SELECT dot_number, 'email', email_address, NULL, 'email', email_address FROM s
    UNION ALL SELECT dot_number, 'domain', email_address, NULL, 'email domain', email_address FROM s
    UNION ALL SELECT dot_number, 'addr', phy_street, phy_zip, 'physical address', phy_street || ', ' || phy_city || ' ' || phy_zip FROM s
    UNION ALL SELECT dot_number, 'addr', carrier_mailing_street, carrier_mailing_zip, 'mailing address',
                     carrier_mailing_street || ', ' || carrier_mailing_city || ' ' || carrier_mailing_zip FROM s
              WHERE upper(trim(carrier_mailing_street)) <> upper(trim(coalesce(phy_street, '')))
    UNION ALL SELECT dot_number, 'person', company_officer_1, phy_state, 'officer', company_officer_1 FROM s
    UNION ALL SELECT dot_number, 'person', company_officer_2, phy_state, 'officer', company_officer_2 FROM s
) WHERE raw IS NOT NULL AND trim(raw) <> '';
