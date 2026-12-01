package com.iflytek.skillhub.auth.token;

import com.iflytek.skillhub.auth.entity.IdentityBinding;
import com.iflytek.skillhub.auth.federation.association.ExternalIdentityRepository;
import com.iflytek.skillhub.auth.federation.core.IdentityCoreMode;
import com.iflytek.skillhub.auth.federation.migration.IdentityBindingReadMetrics;
import com.iflytek.skillhub.auth.federation.migration.LegacyIdentityBindingDualReader;
import com.iflytek.skillhub.auth.repository.IdentityBindingRepository;
import com.iflytek.skillhub.domain.user.UserAccount;
import com.iflytek.skillhub.domain.user.UserAccountRepository;
import com.iflytek.skillhub.domain.user.UserStatus;
import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.jose.JWSHeader;
import com.nimbusds.jose.crypto.RSASSASigner;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.security.authentication.BadCredentialsException;
import org.springframework.security.oauth2.jwt.NimbusJwtDecoder;

import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.interfaces.RSAPublicKey;
import java.time.Instant;
import java.util.Date;
import java.util.List;
import java.util.Optional;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class EnterpriseBearerAuthenticatorTest {

    private static final String ISSUER = "https://id.example/realms/employee";
    private static final String AUDIENCE = "skillhub-deerflow";
    private static final String CLIENT = "deerflow";
    private static final String SUBJECT = "subject-1";
    private static KeyPair signingKey;
    private static KeyPair otherKey;

    private final IdentityBindingRepository bindings = mock(IdentityBindingRepository.class);
    private final UserAccountRepository accounts = mock(UserAccountRepository.class);

    @BeforeAll
    static void keys() throws Exception {
        KeyPairGenerator generator = KeyPairGenerator.getInstance("RSA");
        generator.initialize(2048);
        signingKey = generator.generateKeyPair();
        otherKey = generator.generateKeyPair();
    }

    @Test
    void acceptsOnlySelectedGetRoutesIncludingForwardedRequests() {
        List<String> allowedRoutes = List.of(
                "/api/web/skills",
                "/api/v1/skills/team/skill",
                "/api/v1/skills/team/skill/resolve",
                "/api/v1/skills/team/skill/versions/1.2.3+build",
                "/api/v1/skills/team/skill/versions/1.2.3/download");
        for (String path : allowedRoutes) {
            var request = new MockHttpServletRequest("GET", "/skillhub" + path);
            request.setServletPath(path);
            assertThat(EnterpriseBearerAuthenticator.supports(request)).as(path).isTrue();
            request.setMethod("HEAD");
            assertThat(EnterpriseBearerAuthenticator.supports(request)).as(path).isFalse();
            request.setMethod("POST");
            assertThat(EnterpriseBearerAuthenticator.supports(request)).as(path).isFalse();
        }

        for (String path : List.of(
                "/api/web/skills/", "/api/web/skills/team/skill/resolve", "/api/v1/skills",
                "/api/v1/skills/123/star", "/api/v1/skills/123/rating", "/api/v1/skills/123/subscription",
                "/api/v1/skills/123/reviews", "/api/v1/skills/team/skill/download",
                "/api/v1/skills/team/skill/versions/compare", "/api/v1/skills/team/skill/versions/",
                "/api/v1/skills/team/skill/versions/1.2.3/files", "/api/v1/skills/team//resolve",
                "/api/v1/skills/team/skill/versions/1.2.3/download/",
                "/api/v1/skills/team/skill/versions/1.2.3/download;pathParam=x",
                "/api/v1/skills/team/skill/resolve/extra", "/api/cli/v1/skills/search", "/api/v1/auth/me")) {
            assertThat(EnterpriseBearerAuthenticator.supports(new MockHttpServletRequest("GET", path)))
                    .as(path).isFalse();
        }
    }

    @Test
    void acceptsValidTokenForExactKeycloakBinding() throws Exception {
        var account = new UserAccount("user-1", "Alice", null, null);
        when(bindings.findByProviderCodeAndSubject("keycloak", SUBJECT))
                .thenReturn(Optional.of(new IdentityBinding("user-1", "keycloak", SUBJECT, "employee")));
        when(accounts.findById("user-1")).thenReturn(Optional.of(account));

        assertThat(authenticator().authenticate(sign(claims(), signingKey))).isSameAs(account);
    }

    @Test
    void rejectsSignatureIssuerAudienceAzpTypeExpiryAndSubjectFailuresBeforeAnyLookup() throws Exception {
        var authenticator = authenticator();
        for (String raw : List.of(
                sign(claims(), otherKey),
                sign(claims().issuer(ISSUER + "-other"), signingKey),
                sign(claims().audience("account"), signingKey),
                sign(claims().claim("azp", "another-client"), signingKey),
                sign(claims().claim("typ", "ID"), signingKey),
                sign(claims().claim("typ", null), signingKey),
                sign(claims().expirationTime(Date.from(Instant.now().minusSeconds(1))), signingKey),
                sign(claims().expirationTime(null), signingKey),
                sign(claims().notBeforeTime(Date.from(Instant.now().plusSeconds(60))), signingKey),
                sign(claims().subject(" "), signingKey),
                sign(claims().subject(null), signingKey))) {
            assertThatThrownBy(() -> authenticator.authenticate(raw)).isInstanceOf(BadCredentialsException.class);
        }
        verifyNoInteractions(bindings, accounts);
    }

    @Test
    void reportsMissingPendingAndBlockedAccountStates() throws Exception {
        var authenticator = authenticator();
        var token = sign(claims(), signingKey);
        assertThatThrownBy(() -> authenticator.authenticate(token))
                .isInstanceOf(EnterpriseAccountAccessDeniedException.class)
                .hasMessage("skillhub.enterprise.account.required");
        verifyNoInteractions(accounts);

        when(bindings.findByProviderCodeAndSubject("keycloak", SUBJECT))
                .thenReturn(Optional.of(new IdentityBinding("user-1", "keycloak", SUBJECT, "employee")));
        assertThatThrownBy(() -> authenticator.authenticate(token))
                .isInstanceOf(EnterpriseAccountAccessDeniedException.class)
                .hasMessage("skillhub.enterprise.account.required");

        var account = new UserAccount("user-1", "Alice", null, null);
        when(accounts.findById("user-1")).thenReturn(Optional.of(account));
        account.setStatus(UserStatus.PENDING);
        assertThatThrownBy(() -> authenticator.authenticate(token))
                .isInstanceOf(EnterpriseAccountAccessDeniedException.class)
                .hasMessage("skillhub.enterprise.account.pending");
        for (UserStatus status : List.of(UserStatus.DISABLED, UserStatus.MERGED)) {
            account.setStatus(status);
            assertThatThrownBy(() -> authenticator.authenticate(token))
                    .isInstanceOf(EnterpriseAccountAccessDeniedException.class)
                    .hasMessage("skillhub.enterprise.account.blocked");
        }
    }

    private EnterpriseBearerAuthenticator authenticator() {
        var decoder = NimbusJwtDecoder.withPublicKey((RSAPublicKey) signingKey.getPublic()).build();
        decoder.setJwtValidator(EnterpriseBearerAuthenticator.tokenValidator(ISSUER, AUDIENCE, CLIENT));
        var bindingReader = new LegacyIdentityBindingDualReader(mock(ExternalIdentityRepository.class), bindings,
                mock(IdentityBindingReadMetrics.class));
        return new EnterpriseBearerAuthenticator(decoder, bindingReader, ignored -> IdentityCoreMode.LEGACY, accounts);
    }

    private static JWTClaimsSet.Builder claims() {
        return new JWTClaimsSet.Builder()
                .issuer(ISSUER)
                .audience(List.of("account", AUDIENCE))
                .subject(SUBJECT)
                .expirationTime(Date.from(Instant.now().plusSeconds(300)))
                .claim("typ", "Bearer")
                .claim("azp", CLIENT);
    }

    private static String sign(JWTClaimsSet.Builder claims, KeyPair key) throws Exception {
        var jwt = new SignedJWT(new JWSHeader(JWSAlgorithm.RS256), claims.build());
        jwt.sign(new RSASSASigner(key.getPrivate()));
        return jwt.serialize();
    }
}
