package com.kinnowpay.payments.charge;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;

import javax.sql.DataSource;

import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.stereotype.Component;

import com.kinnowpay.payments.internal.RuntimeSettings;

/**
 * A quicker check for an existing charge: one indexed SELECT in plain JDBC, without loading a
 * JPA entity. Most orders have no charge yet, so the full row is loaded only when one exists.
 *
 * <p>Used on a share of charges, chosen by order ID, set by the runtime setting
 * {@code quick_charge_check_percent} (0 by default, so off), as a new code path is rolled out.
 *
 * <p>Wrong on purpose, for fault F02 (connection pool exhaustion): the connection is given back
 * to the pool only when a charge is found. On the usual path, an order with no charge yet, the
 * method returns early and the connection is never closed, so the pool never gets it back. Each
 * such charge takes one of the pool's 10 connections for good; once all are taken, every request
 * waits 3 s for one and fails. The fix is try-with-resources, which closes on every path.
 */
@Component
public class QuickChargeCheck {

    static final String SETTING = "quick_charge_check_percent";

    private final DataSource dataSource;
    private final RuntimeSettings settings;

    public QuickChargeCheck(DataSource dataSource, RuntimeSettings settings) {
        this.dataSource = dataSource;
        this.settings = settings;
    }

    /** Whether this order uses the quick check: the same order always gets the same answer. */
    public boolean appliesTo(long orderId) {
        return Math.floorMod(orderId, 100) < settings.number(SETTING);
    }

    /** Whether the order already has a charge. */
    public boolean exists(long orderId) {
        try {
            Connection connection = dataSource.getConnection();
            PreparedStatement statement = connection.prepareStatement("SELECT 1 FROM charges WHERE order_id = ?");
            statement.setLong(1, orderId);
            ResultSet rows = statement.executeQuery();
            if (!rows.next()) {
                return false;
            }
            connection.close();
            return true;
        } catch (SQLException error) {
            throw new DataAccessResourceFailureException("charge check failed", error);
        }
    }
}
