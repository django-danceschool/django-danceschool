"""
Tests for danceschool.prerequisites.

PrerequisiteAcknowledgementTest
--------------------------------
Verifies that when a series has a requirement with enforcementMethod='A'
(acknowledgement), the mandatory acknowledge_prerequisites checkbox is injected
into RegistrationContactForm and therefore appears on the student-info page.
"""

from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from danceschool.core.constants import REG_VALIDATION_STR, updateConstant
from danceschool.core.models import (
    Invoice, InvoiceItem, Registration, EventRegistration,
)
from danceschool.core.tests.defaults import DefaultSchoolTestCase

from .models import Requirement


def _make_registration(testcase, **series_kwargs):
    """
    Create a minimal preliminary Invoice + Registration + EventRegistration
    for a new series, set the required session keys, and return
    (invoice, registration).
    """
    expiry = timezone.now() + timedelta(hours=1)

    invoice = Invoice.objects.create(
        status=Invoice.PaymentStatus.preliminary,
        expirationDate=expiry,
    )
    invoice_item = InvoiceItem.objects.create(invoice=invoice, grossTotal=50)
    registration = Registration.objects.create(invoice=invoice)
    EventRegistration.objects.create(
        registration=registration,
        invoiceItem=invoice_item,
        event=testcase.create_series(**series_kwargs),
    )

    session = testcase.client.session
    session[REG_VALIDATION_STR] = {
        'invoice_id': str(invoice.id),
        'invoice_expiry': expiry.isoformat(),
    }
    session.save()
    return invoice, registration


class PrerequisiteAcknowledgementTest(DefaultSchoolTestCase):
    """
    Server-side rendering test: an acknowledgement-enforcement requirement
    must cause the acknowledge_prerequisites checkbox to appear in the
    student-info form.
    """

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.requirement = Requirement.objects.create(
            name='Must have danced before',
            applicableLevel=cls.levelOne,
            enforcementMethod=Requirement.EnforcementChoice.acknowledgement,
        )

    def _make_registration(self):
        """
        Create a minimal preliminary Invoice + Registration + EventRegistration
        for a series at levelOne, set the required session keys, and return
        (invoice, registration).
        """
        expiry = timezone.now() + timedelta(hours=1)

        invoice = Invoice.objects.create(
            status=Invoice.PaymentStatus.preliminary,
            expirationDate=expiry,
        )
        invoice_item = InvoiceItem.objects.create(invoice=invoice, grossTotal=50)

        registration = Registration.objects.create(invoice=invoice)

        series = self.create_series()
        EventRegistration.objects.create(
            registration=registration,
            invoiceItem=invoice_item,
            event=series,
        )

        session = self.client.session
        session[REG_VALIDATION_STR] = {
            'invoice_id': str(invoice.id),
            'invoice_expiry': expiry.isoformat(),
        }
        session.save()

        return invoice, registration

    # -- Tests ----------------------------------------------------------------

    def test_acknowledgement_checkbox_present(self):
        """
        The acknowledge_prerequisites field must appear on the student-info
        page when a series has an acknowledgement-enforcement requirement.
        """
        self._make_registration()
        response = self.client.get(reverse('getStudentInfo'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'acknowledge_prerequisites')

    def test_acknowledgement_checkbox_shows_requirement_name(self):
        """
        The prerequisites must be listed visibly beneath the checkbox (not in
        a tooltip), with a heading for the class and a bullet for each of its
        requirements, so the customer knows what they are agreeing to.
        """
        self._make_registration()
        response = self.client.get(reverse('getStudentInfo'))
        self.assertContains(response, 'Must have danced before')
        self.assertContains(response, '<li>Must have danced before</li>')
        self.assertContains(response, 'alert alert-primary')
        self.assertNotContains(response, 'Prerequisites for the classes you have registered for:')
        self.assertNotContains(response, 'data-toggle="tooltip"')
        self.assertNotContains(response, '&lt;ul&gt;')

    def test_acknowledgement_list_escapes_names(self):
        """
        Requirement names are escaped, and are not treated as template syntax.
        """
        self.requirement.name = '<b>Bold</b> {{ 7*7 }}'
        self.requirement.save()
        try:
            self._make_registration()
            response = self.client.get(reverse('getStudentInfo'))
            self.assertContains(response, '&lt;b&gt;Bold&lt;/b&gt;')
            self.assertNotContains(response, '<b>Bold</b>')
            self.assertContains(response, '{{ 7*7 }}')
        finally:
            self.requirement.name = 'Must have danced before'
            self.requirement.save()

    def test_no_checkbox_without_acknowledgement_requirement(self):
        """
        When the series has no acknowledgement requirement, the checkbox must
        not appear.
        """
        # Temporarily change enforcement to 'warning' so no ack checkbox fires.
        self.requirement.enforcementMethod = Requirement.EnforcementChoice.warning
        self.requirement.save()
        try:
            self._make_registration()
            response = self.client.get(reverse('getStudentInfo'))
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, 'acknowledge_prerequisites')
        finally:
            self.requirement.enforcementMethod = Requirement.EnforcementChoice.acknowledgement
            self.requirement.save()


class SeriesWithoutDescriptionTest(DefaultSchoolTestCase):
    """
    A series with no class description has no dance type level or class that
    a requirement could apply to.  Registration must still work, with
    requirements enabled and defined, and none of them may apply.
    """

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        updateConstant('requirements__enableRequirements', True)
        cls.requirements = [
            Requirement.objects.create(
                name='Acknowledge level one',
                applicableLevel=cls.levelOne,
                enforcementMethod=Requirement.EnforcementChoice.acknowledgement,
            ),
            Requirement.objects.create(
                name='Block level one',
                applicableClass=cls.levelOneClassDescription,
                enforcementMethod=Requirement.EnforcementChoice.error,
            ),
        ]

    def test_get_requirements_is_empty(self):
        series = self.create_series(classDescription=None)
        self.assertIsNone(series.classDescription)
        self.assertFalse(series.getRequirements().exists())

    def test_student_info_page_renders_without_acknowledgement(self):
        invoice, registration = _make_registration(self, classDescription=None)
        response = self.client.get(reverse('getStudentInfo'))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'acknowledge_prerequisites')

    def test_registration_completes(self):
        """The student info can be submitted, with no requirement errors."""
        _make_registration(self, classDescription=None)
        response = self.client.post(reverse('getStudentInfo'), {
            'firstName': 'No',
            'lastName': 'Description',
            'email': 'nodescription@test.com',
            'agreeToPolicies': True,
        }, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.redirect_chain, [(reverse('showRegSummary'), 302)])
