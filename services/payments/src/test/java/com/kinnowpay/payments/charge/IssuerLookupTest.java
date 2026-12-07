package com.kinnowpay.payments.charge;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import org.junit.jupiter.api.Test;

import com.kinnowpay.payments.internal.RuntimeSettings;

/** The list holds the set number of ranges, and the search finds a card's details. */
class IssuerLookupTest {

    private static IssuerLookup lookup(long ranges) {
        RuntimeSettings settings = mock(RuntimeSettings.class);
        when(settings.number(IssuerLookup.SETTING)).thenReturn(ranges);
        return new IssuerLookup(settings);
    }

    @Test
    void offByDefault() {
        assertThat(lookup(0).enabled()).isFalse();
        assertThat(lookup(0).load()).isEmpty();
    }

    @Test
    void theListHoldsTheSetNumberOfRanges() {
        assertThat(lookup(1000).enabled()).isTrue();
        assertThat(lookup(1000).load()).hasSize(1000);
    }

    @Test
    void aCardInARangeGetsThatRangesDetails() {
        // Prefix 40000025 is in the third range, 40000020 to 40000029
        assertThat(lookup(1000).details("4000002512345678"))
                .isEqualTo(new IssuerLookup.CardDetails("State Bank of India", "RuPay", "IN"));
    }

    @Test
    void aCardOutsideEveryRangeHasNoDetails() {
        assertThat(lookup(1000).details("5500000000000004"))
                .isEqualTo(new IssuerLookup.CardDetails(null, null, null));
    }
}
