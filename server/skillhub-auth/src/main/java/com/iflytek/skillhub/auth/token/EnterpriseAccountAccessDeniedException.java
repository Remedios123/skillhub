package com.iflytek.skillhub.auth.token;

import org.springframework.security.access.AccessDeniedException;

import java.util.Locale;

/** The employee authenticated upstream but cannot use a SkillHub account. */
public final class EnterpriseAccountAccessDeniedException extends AccessDeniedException {
    enum Reason { REQUIRED, PENDING, BLOCKED }

    EnterpriseAccountAccessDeniedException(Reason reason) {
        super("skillhub.enterprise.account." + reason.name().toLowerCase(Locale.ROOT));
    }
}
