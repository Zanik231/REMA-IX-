-- Normalize a trailing abbreviated street type from listing address blocks.
CREATE OR REPLACE FUNCTION rema_trim_street_suffix() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.street := regexp_replace(NEW.street, ' +ул[.]?$', '', 'i');
    RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER rema_street_suffix BEFORE INSERT OR UPDATE OF street ON address
FOR EACH ROW WHEN (NEW.street ~* ' +ул[.]?$') EXECUTE FUNCTION rema_trim_street_suffix();
