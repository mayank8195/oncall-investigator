package com.kinnowpay.payments.charge;

import java.math.BigDecimal;
import java.math.RoundingMode;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/**
 * The 3-month instalment offer: what a customer would pay each month instead of all at once.
 *
 * <p>Shown on a share of orders, chosen by order ID, set by {@code instalments.rollout-percent}
 * (0 by default, so off). Turning it on is a deploy that changes that setting.
 */
@Component
public class InstalmentOffer {

    static final int MONTHS = 3;

    private final int rolloutPercent;

    public InstalmentOffer(@Value("${instalments.rollout-percent:0}") int rolloutPercent) {
        this.rolloutPercent = rolloutPercent;
    }

    /** Whether this order is in the rollout: the same order always gets the same answer. */
    public boolean appliesTo(long orderId) {
        return Math.floorMod(orderId, 100) < rolloutPercent;
    }

    /**
     * The monthly amount, in paise, rounded up.
     *
     * <p>Wrong on purpose, for fault F08 (a bug that ships behind a flag): {@code divide} without a
     * rounding mode throws ArithmeticException ("Non-terminating decimal expansion") whenever the
     * exact answer has endless decimals, which is any amount not divisible by 3. About half the
     * orders in the rollout fail. The fix is {@code divide(BigDecimal.valueOf(MONTHS), 0,
     * RoundingMode.CEILING)}.
     */
    public long monthlyPaise(long amountPaise) {
        return BigDecimal.valueOf(amountPaise)
                .divide(BigDecimal.valueOf(MONTHS))
                .setScale(0, RoundingMode.CEILING)
                .longValueExact();
    }
}
