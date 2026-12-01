package com.iflytek.skillhub.auth.token;

import com.iflytek.skillhub.auth.federation.adapter.LegacyOAuthIdentityCoordinate;
import com.iflytek.skillhub.auth.federation.association.EnterpriseIdentityAssociationException;
import com.iflytek.skillhub.auth.federation.core.ExternalIdentityCoordinate;
import com.iflytek.skillhub.auth.federation.core.IdentityCoreActivation;
import com.iflytek.skillhub.auth.federation.core.SubjectRef;
import com.iflytek.skillhub.auth.federation.migration.LegacyIdentityBindingDualReader;
import com.iflytek.skillhub.auth.policy.RouteSecurityPolicyRegistry;
import com.iflytek.skillhub.domain.user.UserAccount;
import com.iflytek.skillhub.domain.user.UserAccountRepository;
import com.iflytek.skillhub.domain.user.UserStatus;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.security.authentication.BadCredentialsException;
import org.springframework.security.oauth2.core.DelegatingOAuth2TokenValidator;
import org.springframework.security.oauth2.core.OAuth2Error;
import org.springframework.security.oauth2.core.OAuth2TokenValidator;
import org.springframework.security.oauth2.core.OAuth2TokenValidatorResult;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.security.oauth2.jwt.JwtException;
import org.springframework.security.oauth2.jwt.JwtIssuerValidator;
import org.springframework.security.oauth2.jwt.JwtTimestampValidator;

import java.time.Duration;
import java.time.Instant;
import java.util.Optional;
import java.util.Set;
import java.util.regex.Pattern;

import static com.iflytek.skillhub.auth.token.EnterpriseAccountAccessDeniedException.Reason.BLOCKED;
import static com.iflytek.skillhub.auth.token.EnterpriseAccountAccessDeniedException.Reason.PENDING;
import static com.iflytek.skillhub.auth.token.EnterpriseAccountAccessDeniedException.Reason.REQUIRED;

/** Resolves a verified employee bearer to an existing SkillHub account. */
public final class EnterpriseBearerAuthenticator {
    public static final String PROVIDER = "enterprise_bearer";
    private static final String KEYCLOAK_BINDING = "keycloak";
    private static final String SEGMENT = "(?!\\.\\.?(?:/|$))[^/;\\\\%]+";
    private static final String SKILL_COORDINATE_PATH = "/api/v1/skills/" + SEGMENT + "/";
    private static final Pattern SKILL_DETAIL_PATH = Pattern.compile(SKILL_COORDINATE_PATH + "(" + SEGMENT + ")");
    private static final Pattern SKILL_READ_PATH = Pattern.compile(
            SKILL_COORDINATE_PATH + SEGMENT + "/(?:resolve|versions/(?!compare$)" + SEGMENT + "(?:/download)?)");
    // These MVC mappings take precedence over /{namespace}/{slug} and are outside the bearer allowlist.
    private static final Set<String> INTERACTION_ROUTES = Set.of("star", "rating", "subscription", "reviews");
    private static final OAuth2Error INVALID_CLAIMS = new OAuth2Error("invalid_token");

    private final JwtDecoder decoder;
    private final LegacyIdentityBindingDualReader bindings;
    private final IdentityCoreActivation identityCoreActivation;
    private final UserAccountRepository accounts;

    public EnterpriseBearerAuthenticator(JwtDecoder decoder,
                                         LegacyIdentityBindingDualReader bindings,
                                         IdentityCoreActivation identityCoreActivation,
                                         UserAccountRepository accounts) {
        this.decoder = decoder;
        this.bindings = bindings;
        this.identityCoreActivation = identityCoreActivation;
        this.accounts = accounts;
    }

    static boolean supports(HttpServletRequest request) {
        String path = RouteSecurityPolicyRegistry.requestPath(request);
        if (!"GET".equals(request.getMethod()) || path == null) {
            return false;
        }
        var detail = SKILL_DETAIL_PATH.matcher(path);
        return "/api/web/skills".equals(path) || SKILL_READ_PATH.matcher(path).matches()
                || (detail.matches() && !INTERACTION_ROUTES.contains(detail.group(1)));
    }

    public static OAuth2TokenValidator<Jwt> tokenValidator(String issuer, String audience, String authorizedParty) {
        return new DelegatingOAuth2TokenValidator<>(new JwtIssuerValidator(issuer),
                new JwtTimestampValidator(Duration.ZERO), jwt -> {
                    var claims = jwt.getClaims();
                    var tokenAudience = jwt.getAudience();
                    Instant expiresAt = jwt.getExpiresAt();
                    if (!"Bearer".equals(claims.get("typ"))
                            || !authorizedParty.equals(claims.get("azp"))
                            || tokenAudience == null || !tokenAudience.contains(audience)
                            || expiresAt == null || !expiresAt.isAfter(Instant.now())
                            || !(claims.get("sub") instanceof String subject) || subject.isBlank()
                            || subject.length() > 256 || subject.codePoints().anyMatch(Character::isISOControl)) {
                        return OAuth2TokenValidatorResult.failure(INVALID_CLAIMS);
                    }
                    return OAuth2TokenValidatorResult.success();
                });
    }

    UserAccount authenticate(String rawToken) {
        Jwt jwt;
        try {
            jwt = decoder.decode(rawToken);
        } catch (JwtException ex) {
            throw new BadCredentialsException("Invalid bearer token", ex);
        }

        UserAccount account = existingUserId(jwt.getSubject())
                .flatMap(accounts::findById)
                .orElseThrow(() -> new EnterpriseAccountAccessDeniedException(REQUIRED));
        if (!account.isActive()) {
            throw new EnterpriseAccountAccessDeniedException(account.getStatus() == UserStatus.PENDING ? PENDING : BLOCKED);
        }
        return account;
    }

    private Optional<String> existingUserId(String subject) {
        var coordinate = new ExternalIdentityCoordinate(Optional.empty(),
                LegacyOAuthIdentityCoordinate.connectionId(KEYCLOAK_BINDING), LegacyOAuthIdentityCoordinate.ISSUER,
                new SubjectRef(LegacyOAuthIdentityCoordinate.SUBJECT_TYPE, subject));
        var mode = identityCoreActivation.modeFor(Optional.empty());
        try {
            return bindings.findExactBinding(mode, coordinate, KEYCLOAK_BINDING, subject).stream()
                    .flatMap(target -> target.userId().stream())
                    .findFirst();
        } catch (EnterpriseIdentityAssociationException ex) {
            throw new EnterpriseAccountAccessDeniedException(BLOCKED);
        }
    }
}
