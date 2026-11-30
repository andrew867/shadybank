-- Add descriptive product metadata only. Existing identifiers and credentials remain unchanged.
ALTER TABLE cards ADD COLUMN IF NOT EXISTS product_type text NOT NULL DEFAULT 'unclassified';
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='cards'::regclass AND conname='card_product_type') THEN
        ALTER TABLE cards ADD CONSTRAINT card_product_type
            CHECK (product_type IN ('unclassified','virtual','magnetic','stored_value','contact_application'));
    END IF;
END $$;
