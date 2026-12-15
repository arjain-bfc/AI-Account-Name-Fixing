-- Records for the name cleanup: active end-user accounts with everything we match on.
-- is_booked = 1  -> keep the LeasePlus name/DBA; otherwise the AI cleans it.
-- Contacts: all of them, active or inactive.
SELECT a.account_id,
       a.crm_created_on,
       a.name,
       a.doing_business_as,
       CASE WHEN EXISTS (SELECT 1 FROM fact.Daily_Snapshot_Lease s WHERE s.customer_account_key = a.account_key)
            THEN 1 ELSE 0 END AS is_booked,
       a.lease_plus_customer_name,
       a.lease_plus_doing_business_as,
       a.phone_number,
       a.email_address,
       a.company_website,
       a.street_address_line_1,
       a.city,
       a.state,
       a.postal_code,
       a.federal_tax_id,
       a.industry_types,
       a.business_type,
       a.record_source,
       c.contact_names,
       c.contact_phones,
       c.contact_emails
FROM dim.Account a
OUTER APPLY (SELECT STRING_AGG(CAST(CONCAT_WS(' ', first_name, last_name) AS VARCHAR(MAX)), ', ') AS contact_names,
                    STRING_AGG(CAST(CONCAT_WS(', ', business_phone_number, mobile_phone_number) AS VARCHAR(MAX)), ', ') AS contact_phones,
                    STRING_AGG(CAST(CONCAT_WS(', ', email_address, email_address_2, email_address_3) AS VARCHAR(MAX)), ', ') AS contact_emails
             FROM dim.Contact
             WHERE parent_account_id = a.account_id) c
WHERE a.status = 'Active'
  AND a.relationship_types LIKE '%end%user%'
ORDER BY a.crm_created_on DESC;
