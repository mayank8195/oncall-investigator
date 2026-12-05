package com.kinnowpay.payments.charge;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.util.stream.LongStream;

import org.junit.jupiter.api.Test;

/** The rollout picks orders by ID, and the monthly amount carries the F08 bug. */
class InstalmentOfferTest {

    @Test
    void offByDefault() {
        InstalmentOffer offer = new InstalmentOffer(0);

        assertThat(offer.appliesTo(1L)).isFalse();
        assertThat(offer.appliesTo(100L)).isFalse();
    }

    @Test
    void rolloutPercentPicksThatShareOfOrders() {
        InstalmentOffer offer = new InstalmentOffer(30);

        long inRollout = LongStream.rangeClosed(1, 1000).filter(offer::appliesTo).count();

        assertThat(inRollout).isEqualTo(300);
    }

    @Test
    void amountDivisibleByThreeWorks() {
        assertThat(new InstalmentOffer(100).monthlyPaise(99_900L)).isEqualTo(33_300L);
    }

    @Test
    void amountNotDivisibleByThreeThrows() {
        // The deliberate bug behind F08
        assertThatThrownBy(() -> new InstalmentOffer(100).monthlyPaise(99_800L))
                .isInstanceOf(ArithmeticException.class)
                .hasMessageContaining("Non-terminating decimal expansion");
    }
}
