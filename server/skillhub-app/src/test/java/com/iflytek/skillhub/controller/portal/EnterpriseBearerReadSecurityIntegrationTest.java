package com.iflytek.skillhub.controller.portal;

import com.iflytek.skillhub.auth.entity.IdentityBinding;
import com.iflytek.skillhub.auth.federation.core.IdentityCoreActivation;
import com.iflytek.skillhub.auth.federation.migration.LegacyIdentityBindingDualReader;
import com.iflytek.skillhub.auth.repository.IdentityBindingRepository;
import com.iflytek.skillhub.auth.token.EnterpriseBearerAuthenticator;
import com.iflytek.skillhub.domain.namespace.Namespace;
import com.iflytek.skillhub.domain.namespace.NamespaceMember;
import com.iflytek.skillhub.domain.namespace.NamespaceMemberRepository;
import com.iflytek.skillhub.domain.namespace.NamespaceRepository;
import com.iflytek.skillhub.domain.namespace.NamespaceRole;
import com.iflytek.skillhub.domain.skill.Skill;
import com.iflytek.skillhub.domain.skill.SkillRepository;
import com.iflytek.skillhub.domain.skill.SkillVersion;
import com.iflytek.skillhub.domain.skill.SkillVersionRepository;
import com.iflytek.skillhub.domain.skill.SkillVersionStatus;
import com.iflytek.skillhub.domain.skill.SkillVisibility;
import com.iflytek.skillhub.domain.user.UserAccount;
import com.iflytek.skillhub.domain.user.UserAccountRepository;
import com.iflytek.skillhub.domain.user.UserStatus;
import com.iflytek.skillhub.dto.PageResponse;
import com.iflytek.skillhub.infra.jpa.SkillSearchDocumentEntity;
import com.iflytek.skillhub.infra.jpa.SkillSearchDocumentJpaRepository;
import com.iflytek.skillhub.repository.GithubSkillSourceQueryRepository;
import com.iflytek.skillhub.repository.SkillSuiteReferenceQueryRepository;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.context.annotation.Bean;
import org.springframework.http.HttpHeaders;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.oauth2.jwt.BadJwtException;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

import static org.hamcrest.Matchers.hasItem;
import static org.hamcrest.Matchers.not;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@SpringBootTest(properties = "skillhub.auth.enforce-active-user-check=true")
@AutoConfigureMockMvc
@ActiveProfiles("test")
class EnterpriseBearerReadSecurityIntegrationTest {
    private static final String VERSION = "1.0.0";

    @Autowired MockMvc mvc;
    @Autowired JwtDecoder jwtDecoder;
    @Autowired IdentityBindingRepository bindings;
    @Autowired UserAccountRepository users;
    @Autowired NamespaceRepository namespaces;
    @Autowired NamespaceMemberRepository members;
    @Autowired SkillRepository skills;
    @Autowired SkillVersionRepository versions;
    @Autowired SkillSearchDocumentJpaRepository searchDocuments;
    @Autowired JdbcTemplate jdbc;
    // The test database lacks the PostgreSQL read models for auxiliary detail fields.
    @MockBean SkillSuiteReferenceQueryRepository suiteReferences;
    @MockBean GithubSkillSourceQueryRepository githubSources;

    private String namespaceSlug;
    private String skillSlug;

    @BeforeEach
    void setUp() {
        when(suiteReferences.findVisibleMemberships(any(), any(), any(), any(), anyInt(), anyInt()))
                .thenReturn(new PageResponse<>(List.of(), 0, 0, 20));
        String suffix = UUID.randomUUID().toString().replace("-", "");
        String memberId = bindEmployee("member", suffix, UserStatus.ACTIVE);
        bindEmployee("outsider", suffix, UserStatus.ACTIVE);
        bindEmployee("pending", suffix, UserStatus.PENDING);
        bindEmployee("blocked", suffix, UserStatus.DISABLED);
        stubSubject("unbound", "unbound-" + suffix);
        doThrow(new BadJwtException("Invalid bearer")).when(jwtDecoder).decode(rawBearer("invalid"));

        namespaceSlug = "team-" + suffix;
        skillSlug = "skill-" + suffix;
        String ownerId = bindEmployee("owner", suffix, UserStatus.ACTIVE);
        Namespace namespace = namespaces.save(new Namespace(namespaceSlug, "Team", ownerId));
        members.save(new NamespaceMember(namespace.getId(), memberId, NamespaceRole.MEMBER));
        Skill skill = skills.save(new Skill(namespace.getId(), skillSlug, ownerId, SkillVisibility.NAMESPACE_ONLY));
        SkillVersion version = new SkillVersion(skill.getId(), VERSION, ownerId);
        version.setStatus(SkillVersionStatus.PUBLISHED);
        version.setPublishedAt(Instant.now());
        version.setDownloadReady(true);
        skill.setLatestVersionId(versions.save(version).getId());
        skills.save(skill);
        searchDocuments.saveAndFlush(new SkillSearchDocumentEntity(skill.getId(), namespace.getId(), namespaceSlug,
                ownerId, skillSlug, "Team skill", "team", skillSlug, "", skill.getVisibility().name(), skill.getStatus().name()));
    }

    @Test
    void usesExistingNamespacePermissionsOnEmployeeReads() throws Exception {
        // The H2 profile covers visibility without PostgreSQL full-text operators.
        mvc.perform(bearer(get("/api/web/skills"), "member"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.data.items[*].slug", hasItem(skillSlug)));
        mvc.perform(bearer(get("/api/web/skills"), "outsider"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.data.items[*].slug", not(hasItem(skillSlug))));
        mvc.perform(bearer(get("/api/v1/skills/{namespace}/{slug}", namespaceSlug, skillSlug), "member"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.data.publishedVersion.version").value(VERSION));
        mvc.perform(bearer(get("/api/v1/skills/{namespace}/{slug}", namespaceSlug, skillSlug), "outsider"))
                .andExpect(status().isForbidden());
        mvc.perform(bearer(get("/api/v1/skills/{namespace}/{slug}/resolve", namespaceSlug, skillSlug), "member"))
                .andExpect(status().isOk());
        mvc.perform(bearer(get("/api/v1/skills/{namespace}/{slug}/versions/{version}", namespaceSlug, skillSlug, VERSION), "member"))
                .andExpect(status().isOk());
        mvc.perform(bearer(get("/api/v1/skills/{namespace}/{slug}/versions/{version}/download",
                namespaceSlug, skillSlug, VERSION), "outsider")).andExpect(status().isForbidden());
    }

    @Test
    void scopedSearchPreservesEmployeeNamespacePermissions() throws Exception {
        mvc.perform(bearer(get("/api/web/skills").param("namespaceScope", "ENTERPRISE"), "member"))
                .andExpect(status().isOk())
                .andExpect(header().string("X-SkillHub-Namespace-Scope", "ENTERPRISE"))
                .andExpect(jsonPath("$.data.items[*].slug", hasItem(skillSlug)));
        mvc.perform(bearer(get("/api/web/skills").param("namespaceScope", "ENTERPRISE"), "outsider"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.items[*].slug", not(hasItem(skillSlug))));
        mvc.perform(bearer(get("/api/web/skills").param("namespaceScope", "PERSONAL"), "member"))
                .andExpect(status().isOk())
                .andExpect(header().string("X-SkillHub-Namespace-Scope", "PERSONAL"))
                .andExpect(jsonPath("$.data.items[*].slug", not(hasItem(skillSlug))));
    }

    @Test
    void personalSearchCountsOnlyDiscoverableSkillsBeforePagination() throws Exception {
        String suffix = UUID.randomUUID().toString().replace("-", "");
        String ownerId = bindEmployee("personal-owner", suffix, UserStatus.ACTIVE);
        Namespace personal = namespaces.save(new Namespace("my-work-" + suffix, "My work", ownerId));
        jdbc.update("UPDATE namespace SET personal = TRUE WHERE id = ?", personal.getId());
        members.save(new NamespaceMember(personal.getId(), ownerId, NamespaceRole.OWNER));
        indexSkillFixture(personal, ownerId, "public-one", SkillVisibility.PUBLIC);
        indexSkillFixture(personal, ownerId, "public-two", SkillVisibility.PUBLIC);
        indexSkillFixture(personal, ownerId, "private-skill", SkillVisibility.PRIVATE);
        indexSkillFixture(personal, ownerId, "members-only", SkillVisibility.NAMESPACE_ONLY);

        mvc.perform(bearer(get("/api/web/skills").param("namespaceScope", "PERSONAL")
                        .param("size", "1").param("page", "1"), "outsider"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.total").value(2))
                .andExpect(jsonPath("$.data.items.length()").value(1));
        mvc.perform(bearer(get("/api/web/skills").param("namespaceScope", "PERSONAL"), "personal-owner"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.total").value(3))
                .andExpect(jsonPath("$.data.items[*].slug", hasItem("members-only")))
                .andExpect(jsonPath("$.data.items[*].slug", not(hasItem("private-skill"))));
        mvc.perform(bearer(get("/api/web/skills").param("namespaceScope", "ENTERPRISE"), "outsider"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.items[*].slug", not(hasItem("public-one"))));
    }

    @Test
    void returnsStableAccountCodesAndNeverDowngradesInvalidBearerToAnonymousSearch() throws Exception {
        assertAccountDenied("unbound", "required");
        assertAccountDenied("pending", "pending");
        assertAccountDenied("blocked", "blocked");
        mvc.perform(bearer(get("/api/web/skills").param("namespaceScope", "PERSONAL"), "invalid"))
                .andExpect(status().isUnauthorized())
                .andExpect(header().doesNotExist("X-SkillHub-Namespace-Scope"));
        mvc.perform(bearer(get("/api/v1/auth/me"), "member")).andExpect(status().isUnauthorized());
        mvc.perform(bearer(get("/api/v1/skills/123/star"), "member")).andExpect(status().isUnauthorized());
        mvc.perform(bearer(post("/api/v1/skills"), "member")).andExpect(status().isUnauthorized());
    }

    private void assertAccountDenied(String bearer, String code) throws Exception {
        mvc.perform(bearer(get("/api/web/skills"), bearer))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.errorCode").value("skillhub.enterprise.account." + code));
    }

    private void indexSkillFixture(Namespace namespace, String ownerId, String slug, SkillVisibility visibility) {
        Skill skill = skills.save(new Skill(namespace.getId(), slug, ownerId, visibility));
        searchDocuments.saveAndFlush(new SkillSearchDocumentEntity(skill.getId(), namespace.getId(),
                namespace.getSlug(), ownerId, slug, slug, slug, slug, "", visibility.name(), skill.getStatus().name()));
    }

    private String bindEmployee(String name, String suffix, UserStatus status) {
        String id = name + "-" + suffix;
        var user = new UserAccount(id, name, null, "");
        user.setStatus(status);
        users.save(user);
        bindings.save(new IdentityBinding(id, "keycloak", id, name));
        stubSubject(name, id);
        return id;
    }

    private void stubSubject(String name, String subject) {
        String bearer = rawBearer(name);
        when(jwtDecoder.decode(bearer)).thenReturn(Jwt.withTokenValue(bearer).header("alg", "RS256").subject(subject).build());
    }

    private static MockHttpServletRequestBuilder bearer(MockHttpServletRequestBuilder request, String name) {
        return request.header(HttpHeaders.AUTHORIZATION, "Bearer " + rawBearer(name));
    }

    private static String rawBearer(String name) {
        return "header." + name + ".signature";
    }

    @TestConfiguration(proxyBeanMethods = false)
    static class EmployeeBearerTestConfig {
        @Bean
        JwtDecoder jwtDecoder() {
            return mock(JwtDecoder.class);
        }

        @Bean
        EnterpriseBearerAuthenticator testEmployeeBearer(JwtDecoder decoder, LegacyIdentityBindingDualReader reader,
                                                         IdentityCoreActivation activation, UserAccountRepository accounts) {
            return new EnterpriseBearerAuthenticator(decoder, reader, activation, accounts);
        }
    }
}
