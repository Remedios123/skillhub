package com.iflytek.skillhub.auth.config;

import com.iflytek.skillhub.auth.federation.association.ExternalIdentityRepository;
import com.iflytek.skillhub.auth.federation.core.IdentityCoreActivation;
import com.iflytek.skillhub.auth.federation.core.IdentityCoreMode;
import com.iflytek.skillhub.auth.federation.migration.IdentityBindingReadMetrics;
import com.iflytek.skillhub.auth.federation.migration.LegacyIdentityBindingDualReader;
import com.iflytek.skillhub.auth.repository.IdentityBindingRepository;
import com.iflytek.skillhub.auth.token.EnterpriseBearerAuthenticator;
import com.iflytek.skillhub.domain.user.UserAccountRepository;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;

class EnterpriseBearerConfigurationTest {
    private final ApplicationContextRunner contexts = new ApplicationContextRunner()
            .withUserConfiguration(EnterpriseBearerConfiguration.class)
            .withBean(LegacyIdentityBindingDualReader.class, () -> new LegacyIdentityBindingDualReader(
                    mock(ExternalIdentityRepository.class), mock(IdentityBindingRepository.class),
                    IdentityBindingReadMetrics.noop()))
            .withBean(IdentityCoreActivation.class, () -> ignored -> IdentityCoreMode.LEGACY)
            .withBean(UserAccountRepository.class, () -> mock(UserAccountRepository.class));

    @Test
    void isDisabledByDefault() {
        contexts.run(context -> assertThat(context).doesNotHaveBean(EnterpriseBearerAuthenticator.class));
    }

    @Test
    void requiresCompleteDedicatedClientConfigurationWhenEnabled() {
        var enabled = contexts.withPropertyValues(
                "skillhub.enterprise.bearer.enabled=true",
                "spring.security.oauth2.client.provider.keycloak.issuer-uri=https://id.example/realms/employee",
                "spring.security.oauth2.client.registration.keycloak.client-id=skillhub",
                "skillhub.enterprise.bearer.authorized-party=deerflow");
        enabled.run(context -> assertThat(context).hasFailed());
        enabled.withPropertyValues("skillhub.enterprise.bearer.audience=account")
                .run(context -> assertThat(context).hasFailed());
        enabled.withPropertyValues("skillhub.enterprise.bearer.audience=skillhub-deerflow")
                .run(context -> assertThat(context).hasSingleBean(EnterpriseBearerAuthenticator.class));
    }
}
