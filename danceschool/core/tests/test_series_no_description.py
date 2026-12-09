'''
A class series normally has a class description, which supplies its title,
slug and dance type level.  These tests check that a series without one (and
so with no name) is handled gracefully wherever the description is used.
'''
from django.test import RequestFactory

from danceschool.core.models import (
    Customer, EventRegistration, Invoice, InvoiceItem, Registration,
)
from danceschool.core.serializers import EventSerializer

from .defaults import DefaultSchoolTestCase


class SeriesWithoutDescriptionTest(DefaultSchoolTestCase):

    def setUp(self):
        self.series = self.create_series(classDescription=None)
        self.series.capacity = 10
        self.series.save()

    def test_has_no_name_or_description(self):
        self.assertIsNone(self.series.classDescription)
        self.assertEqual(self.series.name, '')
        self.assertEqual(self.series.description, '')
        self.assertEqual(str(self.series), 'Class Series')

    def test_url_is_none(self):
        self.assertIsNone(self.series.url)

    def test_dance_type_roles_is_none(self):
        self.assertIsNone(self.series.danceTypeRoles)

    def test_available_roles_is_empty(self):
        self.assertEqual(list(self.series.availableRoles), [])

    def test_capacity_for_role_is_overall_capacity(self):
        for role in self.defaultDanceRoles:
            self.assertEqual(self.series.capacityForRole(role), 10)
            self.assertEqual(self.series.capacityForRole(role.id), 10)

    def test_roles_still_split_capacity_with_a_description(self):
        ''' Control: with a description, capacity is divided among the roles. '''
        series = self.create_series()
        series.capacity = 10
        series.save()
        self.assertEqual(series.availableRoles.count(), 2)
        for role in self.defaultDanceRoles:
            self.assertEqual(series.capacityForRole(role), 5)

    def test_custom_event_roles_are_still_used(self):
        from danceschool.core.models import EventRole
        lead = self.defaultDanceRoles.get(name='Lead')
        EventRole.objects.create(event=self.series, role=lead, capacity=3)
        self.assertEqual(list(self.series.availableRoles), [lead])
        self.assertEqual(self.series.capacityForRole(lead), 3)

    def test_event_serializer(self):
        request = RequestFactory().get('/')
        data = EventSerializer(self.series, context={'request': request}).data
        self.assertEqual(data['id'], self.series.id)
        self.assertEqual(data['name'], '')

    def test_customer_series_registered(self):
        customer = Customer.objects.create(
            first_name='No', last_name='Description', email='nodesc@test.com'
        )
        invoice = Invoice.objects.create(status=Invoice.PaymentStatus.preliminary)
        invoice_item = InvoiceItem.objects.create(invoice=invoice, grossTotal=10)
        registration = Registration.objects.create(invoice=invoice, final=True)
        EventRegistration.objects.create(
            registration=registration, invoiceItem=invoice_item,
            event=self.series, customer=customer,
        )

        # Neither form of the listing may fail.
        by_month = customer.getSeriesRegistered(
            year=self.series.year, month=self.series.month, counter=True
        )
        self.assertEqual(len(by_month), 1)
        self.assertTrue(by_month[0].startswith('1x: '))
        self.assertEqual(len(customer.getSeriesRegistered(counter=True)), 1)
