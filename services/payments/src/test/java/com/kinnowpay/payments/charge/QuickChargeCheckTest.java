package com.kinnowpay.payments.charge;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.util.stream.LongStream;

import javax.sql.DataSource;

import org.junit.jupiter.api.Test;

import com.kinnowpay.payments.internal.RuntimeSettings;

/** The rollout picks orders by ID, and the check carries the F02 bug. The database is mocked. */
class QuickChargeCheckTest {

    private final DataSource dataSource = mock(DataSource.class);
    private final Connection connection = mock(Connection.class);
    private final ResultSet rows = mock(ResultSet.class);

    private QuickChargeCheck check(int percent) throws Exception {
        PreparedStatement statement = mock(PreparedStatement.class);
        when(dataSource.getConnection()).thenReturn(connection);
        when(connection.prepareStatement(anyString())).thenReturn(statement);
        when(statement.executeQuery()).thenReturn(rows);
        RuntimeSettings settings = mock(RuntimeSettings.class);
        when(settings.number(QuickChargeCheck.SETTING)).thenReturn((long) percent);
        return new QuickChargeCheck(dataSource, settings);
    }

    @Test
    void offByDefault() throws Exception {
        QuickChargeCheck check = check(0);

        assertThat(check.appliesTo(1L)).isFalse();
        assertThat(check.appliesTo(100L)).isFalse();
    }

    @Test
    void percentPicksThatShareOfOrders() throws Exception {
        QuickChargeCheck check = check(30);

        long using = LongStream.rangeClosed(1, 1000).filter(check::appliesTo).count();

        assertThat(using).isEqualTo(300);
    }

    @Test
    void aFoundChargeGivesTheConnectionBack() throws Exception {
        when(rows.next()).thenReturn(true);

        assertThat(check(100).exists(42L)).isTrue();
        verify(connection).close();
    }

    @Test
    void noChargeKeepsTheConnection() throws Exception {
        // The deliberate bug behind F02
        when(rows.next()).thenReturn(false);

        assertThat(check(100).exists(42L)).isFalse();
        verify(connection, never()).close();
    }
}
