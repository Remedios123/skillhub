package com.iflytek.skillhub.auth.config;

import com.iflytek.skillhub.auth.federation.core.IdentityCoreActivation;
import com.iflytek.skillhub.auth.federation.migration.LegacyIdentityBindingDualReader;
import com.iflytek.skillhub.auth.token.EnterpriseBearerAuthenticator;
import com.iflytek.skillhub.domain.user.UserAccountRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.security.oauth2.jose.jws.SignatureAlgorithm;
import org.springframework.security.oauth2.jwt.NimbusJwtDecoder;
import org.springframework.util.Assert;
import org.springframework.web.client.RestTemplate;

import java.net.URI;

/** Configures employee bearer authentication only when explicitly enabled. */
@Configuration(proxyBeanMethods = false)
@ConditionalOnProperty(name = "skillhub.enterprise.bearer.enabled", havingValue = "true")
public class EnterpriseBearerConfiguration {

    @Bean
    EnterpriseBearerAuthenticator enterpriseBearerAuthenticator(
            @Value("${spring.security.oauth2.client.provider.keycloak.issuer-uri:}") String issuer,
            @Value("${spring.security.oauth2.client.registration.keycloak.client-id:}") String browserClientId,
            @Value("${skillhub.enterprise.bearer.audience:}") String audience,
            @Value("${skillhub.enterprise.bearer.authorized-party:}") String authorizedParty,
            LegacyIdentityBindingDualReader bindings,
            IdentityCoreActivation activation,
            UserAccountRepository accounts) {
        URI realm = URI.create(issuer);
        Assert.isTrue("https".equals(realm.getScheme()) && realm.getHost() != null
                        && realm.getRawPath().matches(".*/realms/[^/]+")
                        && realm.getRawUserInfo() == null && realm.getRawQuery() == null && realm.getRawFragment() == null,
                "Enterprise bearer authentication requires an HTTPS Keycloak realm issuer");
        Assert.hasText(browserClientId, "Enterprise bearer authentication requires the Keycloak browser client");
        Assert.hasText(authorizedParty, "Enterprise bearer authentication requires the DeerFlow OAuth client ID");
        Assert.isTrue(!authorizedParty.equals(browserClientId), "DeerFlow and SkillHub must use separate OAuth clients");
        Assert.hasText(audience, "Enterprise bearer authentication requires a dedicated audience");
        Assert.isTrue(!audience.equals("account") && !audience.equals(browserClientId)
                        && !audience.equals(authorizedParty), "Enterprise bearer authentication requires a dedicated audience");

        var requestFactory = new SimpleClientHttpRequestFactory();
        requestFactory.setConnectTimeout(3000);
        requestFactory.setReadTimeout(3000);
        var decoder = NimbusJwtDecoder.withJwkSetUri(issuer + "/protocol/openid-connect/certs")
                .jwsAlgorithm(SignatureAlgorithm.RS256)
                .restOperations(new RestTemplate(requestFactory))
                .build();
        decoder.setJwtValidator(EnterpriseBearerAuthenticator.tokenValidator(issuer, audience, authorizedParty));
        return new EnterpriseBearerAuthenticator(decoder, bindings, activation, accounts);
    }
}
