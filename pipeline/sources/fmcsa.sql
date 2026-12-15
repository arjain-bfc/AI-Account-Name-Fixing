-- FMCSA motor-carrier census (+ carrier emails, joined on DOT number). One record per DOT number.
-- Raw values only: the library step (normalize.py) turns them into search keys.
CREATE OR REPLACE TEMP VIEW s AS
SELECT c.*, e.email_address
FROM read_csv('{DATA}/sources/fmcsa_census.csv', all_varchar = true) c
LEFT JOIN read_csv('{DATA}/sources/fmcsa_emails.csv', all_varchar = true) e USING (dot_number);

INSERT INTO rec SELECT DISTINCT ON (dot_number) 'FMCSA', dot_number, legal_name,
       CASE status_code WHEN 'A' THEN 'active' ELSE 'inactive' END, phy_street, phy_city, phy_state, zip5(phy_zip), 'USDOT ' || dot_number
FROM s;

INSERT INTO nm SELECT DISTINCT 'FMCSA', dot_number, n, t FROM s,
    (VALUES (legal_name, 'legal'), (dba_name, 'dba')) v(n, t) WHERE n IS NOT NULL;

INSERT INTO kraw SELECT DISTINCT 'FMCSA', dot_number, key_type, raw, coalesce(extra, ''), role, shown FROM (
    SELECT dot_number, 'phone' key_type, phone raw, NULL extra, 'main phone' role, phone shown FROM s
    UNION ALL SELECT dot_number, 'phone', cell_phone, NULL, 'cell phone', cell_phone FROM s
    UNION ALL SELECT dot_number, 'email', email_address, NULL, 'email', email_address FROM s
    UNION ALL SELECT dot_number, 'domain', email_address, NULL, 'email domain', email_address FROM s
    UNION ALL SELECT dot_number, 'addr', phy_street, phy_zip, 'physical address', phy_street || ', ' || phy_city || ' ' || phy_zip FROM s
    UNION ALL SELECT dot_number, 'person', company_officer_1, phy_state, 'officer', company_officer_1 FROM s
    UNION ALL SELECT dot_number, 'person', company_officer_2, phy_state, 'officer', company_officer_2 FROM s
) WHERE raw IS NOT NULL AND trim(raw) <> '';
