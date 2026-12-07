package com.kinnowpay.payments.charge;

import java.util.ArrayList;
import java.util.List;

import org.springframework.stereotype.Component;

import com.kinnowpay.payments.internal.RuntimeSettings;

/**
 * Finds what a card is (its issuing bank, scheme and country) from the card-range list: each
 * range of card-number prefixes (the first 8 digits, the BIN) belongs to one issuer.
 *
 * <p>Used when the runtime setting {@code issuer_lookup_ranges}, the number of ranges in the
 * list, is above 0 (0 by default, so off). The list stands in for a provider's file; it is
 * built here instead of read.
 *
 * <p>Wrong on purpose, for fault F04 (garbage-collection pressure): {@link #find} builds the
 * whole list again every time it is called, instead of once, and {@link #details} calls it once
 * for each detail, so every charge builds the list three times. That is millions of small objects
 * per charge, still alive whenever a collection runs, so the collector has to copy them each time:
 * it runs many times a second, takes a large share of payments' one CPU, and every charge waits
 * behind it. When charges arrive faster than the CPU can finish them, they pile up, each holding a
 * list, and the heap runs out (OutOfMemoryError): the JVM exits and is restarted. The fix is to
 * build the list once.
 */
@Component
public class IssuerLookup {

    static final String SETTING = "issuer_lookup_ranges";

    private static final String[] ISSUERS = {"HDFC Bank", "ICICI Bank", "State Bank of India", "Axis Bank",
        "Kotak Mahindra Bank", "Yes Bank", "IndusInd Bank", "Punjab National Bank"};
    private static final String[] SCHEMES = {"Visa", "Mastercard", "RuPay"};

    /** Card numbers whose first 8 digits are from low to high, both included, are the issuer's. */
    record CardRange(long low, long high, String issuer, String scheme, String country) {
    }

    /** What the lookup found; a field is null when no range holds the card. */
    public record CardDetails(String issuer, String scheme, String country) {
    }

    private final RuntimeSettings settings;

    public IssuerLookup(RuntimeSettings settings) {
        this.settings = settings;
    }

    public boolean enabled() {
        return settings.number(SETTING) > 0;
    }

    public CardDetails details(String cardNumber) {
        CardRange forIssuer = find(cardNumber);
        CardRange forScheme = find(cardNumber);
        CardRange forCountry = find(cardNumber);
        return new CardDetails(
                forIssuer == null ? null : forIssuer.issuer(),
                forScheme == null ? null : forScheme.scheme(),
                forCountry == null ? null : forCountry.country());
    }

    /** The range holding the card, by binary search over the list, or null. */
    CardRange find(String cardNumber) {
        List<CardRange> ranges = load();
        long prefix = Long.parseLong(cardNumber.substring(0, 8));
        int low = 0;
        int high = ranges.size() - 1;
        while (low <= high) {
            int middle = (low + high) >>> 1;
            CardRange range = ranges.get(middle);
            if (prefix < range.low()) {
                high = middle - 1;
            } else if (prefix > range.high()) {
                low = middle + 1;
            } else {
                return range;
            }
        }
        return null;
    }

    /** The card-range list, sorted by prefix; empty when the lookup is off. */
    List<CardRange> load() {
        long count = settings.number(SETTING);
        List<CardRange> ranges = new ArrayList<>();
        for (long i = 0; i < count; i++) {
            long low = 40_000_000L + i * 10;
            ranges.add(new CardRange(low, low + 9, ISSUERS[(int) (i % ISSUERS.length)],
                    SCHEMES[(int) (i % SCHEMES.length)], "IN"));
        }
        return ranges;
    }
}
