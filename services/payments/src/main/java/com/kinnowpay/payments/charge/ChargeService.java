package com.kinnowpay.payments.charge;

import java.util.Optional;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.stereotype.Service;

import com.kinnowpay.payments.bank.BankAuthorization;
import com.kinnowpay.payments.bank.BankClient;

/** Charges an order through the bank and records the outcome. */
@Service
public class ChargeService {

    static final String APPROVED = "approved";
    static final String DECLINED = "declined";

    private static final Logger log = LoggerFactory.getLogger(ChargeService.class);

    private final ChargeRepository charges;
    private final BankClient bank;
    private final InstalmentOffer instalments;
    private final QuickChargeCheck quickCheck;
    private final IssuerLookup issuers;

    public ChargeService(ChargeRepository charges, BankClient bank, InstalmentOffer instalments,
            QuickChargeCheck quickCheck, IssuerLookup issuers) {
        this.charges = charges;
        this.bank = bank;
        this.instalments = instalments;
        this.quickCheck = quickCheck;
        this.issuers = issuers;
    }

    /**
     * Charges an order once. A repeated request for the same order returns the first charge and
     * does not call the bank again.
     *
     * <p>The method is deliberately not @Transactional: a transaction would hold a database
     * connection for as long as the bank takes to answer.
     */
    public Charge charge(ChargeRequest request, String requestId) {
        Optional<Charge> existing = findExisting(request.orderId());
        if (existing.isPresent()) {
            log.info("charge already exists: order_id={} request_id={}", request.orderId(), requestId);
            return existing.get();
        }

        if (instalments.appliesTo(request.orderId())) {
            log.info("instalment offer: order_id={} months={} monthly_paise={} request_id={}",
                    request.orderId(), InstalmentOffer.MONTHS,
                    instalments.monthlyPaise(request.amountPaise()), requestId);
        }

        if (issuers.enabled()) {
            IssuerLookup.CardDetails card = issuers.details(request.cardNumber());
            log.debug("card: order_id={} issuer={} scheme={} country={} request_id={}",
                    request.orderId(), card.issuer(), card.scheme(), card.country(), requestId);
        }

        BankAuthorization authorization = bank.authorize(
                request.amountPaise(), request.cardNumber(), request.merchantId(), requestId);

        Charge charge = new Charge(
                request.orderId(),
                request.amountPaise(),
                request.cardNumber(),
                request.merchantId(),
                authorization.approved() ? APPROVED : DECLINED,
                authorization.reference());
        try {
            charge = charges.save(charge);
        } catch (DataIntegrityViolationException duplicate) {
            // Another request charged the same order between our check and our save
            return charges.findByOrderId(request.orderId()).orElseThrow(() -> duplicate);
        }
        log.info("charge recorded: order_id={} status={} request_id={}",
                charge.getOrderId(), charge.getStatus(), requestId);
        return charge;
    }

    private Optional<Charge> findExisting(long orderId) {
        // The quick check answers "no charge yet" without JPA; only a "yes" needs the full row
        if (quickCheck.appliesTo(orderId) && !quickCheck.exists(orderId)) {
            return Optional.empty();
        }
        return charges.findByOrderId(orderId);
    }

    public Optional<Charge> find(long id) {
        return charges.findById(id);
    }
}
