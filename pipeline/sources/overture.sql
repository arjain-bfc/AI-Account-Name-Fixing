-- Overture Maps places, November 2026 release. US rows only (Canadian/Mexican rows caught by the download boxes dropped).
-- feed = where Overture got the place: meta (Facebook pages), BrightQuery (filings-based), Microsoft (Bing), Foursquare ...
CREATE OR REPLACE TEMP VIEW s AS
SELECT *, substr(region, 4) st,
       array_to_string(list_filter(list_distinct(sources), lambda x: x NOT IN ('Overture', 'Overture-signals')), '+') feed
FROM '{DATA}/sources/overture_us_places.parquet' WHERE region LIKE 'US-%';

INSERT INTO rec SELECT 'Overture', id, name, coalesce(status, 'unknown'), street, town, st, zip5(postcode),
       'feed: ' || feed || coalesce(' | ' || category, '') || coalesce(' | ' || array_to_string(socials, ' '), '')
FROM s;

INSERT INTO nm SELECT 'Overture', id, name, 'listing (' || feed || ')' FROM s WHERE name IS NOT NULL;

INSERT INTO kraw SELECT DISTINCT 'Overture', id, key_type, raw, coalesce(extra, ''), role || ' (' || feed || ')', shown FROM (
    SELECT id, feed, 'phone' key_type, p raw, NULL extra, 'listing phone' role, p shown FROM (SELECT id, feed, unnest(phones) p FROM s)
    UNION ALL SELECT id, feed, 'email', e, NULL, 'listing email', e FROM (SELECT id, feed, unnest(emails) e FROM s)
    UNION ALL SELECT id, feed, 'domain', e, NULL, 'listing email domain', e FROM (SELECT id, feed, unnest(emails) e FROM s)
    UNION ALL SELECT id, feed, 'domain', w, NULL, 'listing website', w FROM (SELECT id, feed, unnest(websites) w FROM s)
    UNION ALL SELECT id, feed, 'addr', street, postcode, 'listing address', street || ', ' || town || ' ' || postcode FROM s
) WHERE raw IS NOT NULL AND trim(raw) <> '';
