import json
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from ..models import Registration, Invoice, InvoiceItem, EventRole
from ..constants import updateConstant, REG_VALIDATION_STR
from .defaults import DefaultSchoolTestCase


class PurchasableItemsViewTest(DefaultSchoolTestCase):
    '''
    Tests for the PurchasableItemsView API endpoint, which returns the set of
    items available for purchase (events, merch, etc.) along with their
    serialized variants.
    '''

    def setUp(self):
        self.series = self.create_series()

    def test_returns_event_when_registration_enabled(self):
        response = self.client.get(reverse('purchasableItems'))
        self.assertEqual(response.status_code, 200)
        ids = [item.get('id') for item in response.json().get('results', [])]
        self.assertIn(self.series.id, ids)

    def test_empty_results_when_registration_disabled(self):
        updateConstant('registration__registrationEnabled', False)
        try:
            response = self.client.get(reverse('purchasableItems'))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json().get('results', []), [])
        finally:
            updateConstant('registration__registrationEnabled', True)

    def test_event_without_explicit_roles_uses_dancetype_roles(self):
        '''
        When no EventRole records exist, VariantsField falls back to the
        DanceType roles. The default test DanceType (Lindy Hop) has Lead and
        Follow, so those SKUs should appear instead of a GENERAL variant.
        '''
        lead = self.defaultDanceRoles.get(name='Lead')
        follow = self.defaultDanceRoles.get(name='Follow')
        response = self.client.get(reverse('purchasableItems'))
        item = next(
            x for x in response.json()['results'] if x.get('id') == self.series.id
        )
        skus = [v['sku'] for v in item['variants']]
        self.assertIn(f'EVENT_{self.series.id}_ROLE_{lead.id}', skus)
        self.assertIn(f'EVENT_{self.series.id}_ROLE_{follow.id}', skus)
        self.assertNotIn(f'EVENT_{self.series.id}_GENERAL', skus)
        self.assertFalse(any(v.get('dropIn') for v in item['variants']))

    def test_event_with_roles_exposes_role_variants(self):
        lead = self.defaultDanceRoles.get(name='Lead')
        follow = self.defaultDanceRoles.get(name='Follow')
        er_lead = EventRole.objects.create(event=self.series, role=lead, capacity=10)
        er_follow = EventRole.objects.create(event=self.series, role=follow, capacity=10)

        response = self.client.get(reverse('purchasableItems'))
        item = next(
            x for x in response.json()['results'] if x.get('id') == self.series.id
        )
        skus = [v['sku'] for v in item['variants']]
        self.assertIn(f'EVENT_{self.series.id}_ROLE_{lead.id}', skus)
        self.assertIn(f'EVENT_{self.series.id}_ROLE_{follow.id}', skus)
        # With roles defined there is no general admission variant
        self.assertNotIn(f'EVENT_{self.series.id}_GENERAL', skus)

    def test_dropin_variant_absent_for_online_registration(self):
        self.series.allowDropins = True
        self.series.save()
        response = self.client.get(reverse('purchasableItems'))
        item = next(
            x for x in response.json()['results'] if x.get('id') == self.series.id
        )
        self.assertFalse(any(v.get('dropIn') for v in item['variants']))

    def test_dropin_variant_shown_at_door(self):
        self.series.allowDropins = True
        self.series.save()
        self.client.force_login(self.superuser)
        response = self.client.get(reverse('purchasableItems') + '?payAtDoor=true')
        item = next(
            x for x in response.json()['results'] if x.get('id') == self.series.id
        )
        self.assertTrue(any(v.get('dropIn') for v in item['variants']))

    def test_dropin_variant_not_shown_without_door_permission(self):
        '''
        A non-staff user passing payAtDoor=true should not receive drop-in
        variants — the permission check must prevent it.
        '''
        self.series.allowDropins = True
        self.series.save()
        self.client.force_login(self.nonStaffUser)
        response = self.client.get(reverse('purchasableItems') + '?payAtDoor=true')
        item = next(
            x for x in response.json()['results'] if x.get('id') == self.series.id
        )
        self.assertFalse(any(v.get('dropIn') for v in item['variants']))


class CartViewTest(DefaultSchoolTestCase):
    '''
    Tests for the CartView REST endpoint, which provides a persistent
    JSON-based shopping cart used for both online and at-the-door registration.
    '''

    def setUp(self):
        self.series = self.create_series()

    def _cart_post(self, items, checkout=False, extra=None, as_door=False):
        '''POST JSON to the cart endpoint. Pass as_door=True for door registrations.'''
        data = {'items': items, 'checkout': checkout}
        if as_door:
            data['payAtDoor'] = True
        if extra:
            data.update(extra)
        if as_door:
            self.client.force_login(self.superuser)
        return self.client.post(
            reverse('cart'),
            data=json.dumps(data),
            content_type='application/json',
        )

    def _general_sku(self):
        return f'EVENT_{self.series.id}_GENERAL'

    # --- Basic cart operations ---

    def test_get_returns_empty_cart(self):
        response = self.client.get(reverse('cart'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {})

    def test_post_adds_item_and_get_reflects_it(self):
        self._cart_post([
            {'item_type': 'Event', 'item_id': self.series.id,
             'sku': self._general_sku(), 'quantity': 1}
        ])
        response = self.client.get(reverse('cart'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json().get('items', [])), 1)

    def test_post_returns_validated_cart(self):
        sku = self._general_sku()
        response = self._cart_post([
            {'item_type': 'Event', 'item_id': self.series.id, 'sku': sku, 'quantity': 1}
        ])
        self.assertEqual(response.status_code, 200)
        items = response.json().get('items', [])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['sku'], sku)

    def test_post_rejects_nonexistent_item(self):
        response = self._cart_post([
            {'item_type': 'Event', 'item_id': 99999,
             'sku': 'EVENT_99999_GENERAL', 'quantity': 1}
        ])
        self.assertEqual(response.status_code, 400)

    def test_delete_removes_item_from_cart(self):
        self._cart_post([
            {'item_type': 'Event', 'item_id': self.series.id,
             'sku': self._general_sku(), 'quantity': 1}
        ])
        response = self.client.delete(
            reverse('cart'),
            data=json.dumps({'item_id': self.series.id}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json().get('items', [])), 0)

    # --- Checkout ---

    def test_checkout_creates_invoice_and_redirects(self):
        response = self._cart_post(
            items=[{'item_type': 'Event', 'item_id': self.series.id,
                    'sku': self._general_sku(), 'quantity': 1}],
            checkout=True,
        )
        self.assertRedirects(
            response, reverse('getStudentInfo'), fetch_redirect_response=False
        )
        invoice_id = self.client.session[REG_VALIDATION_STR].get('invoice_id')
        self.assertIsNotNone(invoice_id)
        invoice = Invoice.objects.get(id=invoice_id)
        self.assertEqual(invoice.grossTotal, self.series.getBasePrice())

    def test_checkout_creates_registration_with_event_registration(self):
        self._cart_post(
            items=[{'item_type': 'Event', 'item_id': self.series.id,
                    'sku': self._general_sku(), 'quantity': 1}],
            checkout=True,
        )
        invoice = Invoice.objects.get(
            id=self.client.session[REG_VALIDATION_STR]['invoice_id']
        )
        reg = Registration.objects.filter(invoice=invoice).first()
        self.assertIsNotNone(reg)
        self.assertTrue(reg.eventregistration_set.filter(event=self.series).exists())
        self.assertFalse(reg.final)

    def test_checkout_stores_invoice_expiry_in_session(self):
        self._cart_post(
            items=[{'item_type': 'Event', 'item_id': self.series.id,
                    'sku': self._general_sku(), 'quantity': 1}],
            checkout=True,
        )
        self.assertIn(
            'invoice_expiry',
            self.client.session.get(REG_VALIDATION_STR, {})
        )

    def test_discount_code_stored_in_invoice_data(self):
        self._cart_post(
            items=[{'item_type': 'Event', 'item_id': self.series.id,
                    'sku': self._general_sku(), 'quantity': 1}],
            checkout=True,
            extra={'discount_code': 'TESTCODE'},
        )
        invoice = Invoice.objects.get(
            id=self.client.session[REG_VALIDATION_STR]['invoice_id']
        )
        self.assertEqual(invoice.data.get('discount_code'), 'TESTCODE')

    def test_full_checkout_flow_reaches_summary(self):
        '''Cart checkout -> student info -> registration summary.'''
        self._cart_post(
            items=[{'item_type': 'Event', 'item_id': self.series.id,
                    'sku': self._general_sku(), 'quantity': 1}],
            checkout=True,
        )
        response = self.client.post(reverse('getStudentInfo'), {
            'firstName': 'Cart',
            'lastName': 'Tester',
            'email': 'cart@test.com',
            'agreeToPolicies': True,
        }, follow=True)
        self.assertEqual(response.redirect_chain, [(reverse('showRegSummary'), 302)])
        self.assertEqual(
            response.context_data['invoice'].grossTotal, self.series.getBasePrice()
        )

    # --- Variant handling ---

    def test_role_variant_accepted_in_cart(self):
        lead = self.defaultDanceRoles.get(name='Lead')
        er = EventRole.objects.create(event=self.series, role=lead, capacity=10)
        sku = f'EVENT_{self.series.id}_ROLE_{er.id}'
        response = self._cart_post([
            {'item_type': 'Event', 'item_id': self.series.id, 'sku': sku, 'quantity': 1}
        ])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['items'][0]['sku'], sku)

    def test_role_variant_creates_correct_event_registration(self):
        lead = self.defaultDanceRoles.get(name='Lead')
        EventRole.objects.create(event=self.series, role=lead, capacity=10)
        sku = f'EVENT_{self.series.id}_ROLE_{lead.id}'
        self._cart_post(
            items=[{'item_type': 'Event', 'item_id': self.series.id,
                    'sku': sku, 'quantity': 1}],
            checkout=True,
        )
        invoice = Invoice.objects.get(
            id=self.client.session[REG_VALIDATION_STR]['invoice_id']
        )
        reg = Registration.objects.filter(invoice=invoice).first()
        event_reg = reg.eventregistration_set.filter(event=self.series).first()
        self.assertIsNotNone(event_reg)
        self.assertEqual(event_reg.role, lead)

    # --- Drop-in ---

    def test_dropin_rejected_for_online_registration(self):
        response = self._cart_post([
            {'item_type': 'Event', 'item_id': self.series.id,
             'sku': self._general_sku(), 'quantity': 1, 'dropIn': True}
        ])
        self.assertEqual(response.status_code, 400)

    def test_dropin_accepted_at_door(self):
        self.series.allowDropins = True
        self.series.save()
        response = self._cart_post(
            items=[{'item_type': 'Event', 'item_id': self.series.id,
                    'sku': self._general_sku(), 'quantity': 1, 'dropIn': True}],
            as_door=True,
        )
        self.assertEqual(response.status_code, 200)

    # --- Closed registration ---

    def _closed_series(self):
        '''A series whose registrationOpenDate has not yet been reached.'''
        series = self.create_series()
        series.registrationOpenDate = timezone.now() + timedelta(days=30)
        series.save()
        series.refresh_from_db()
        self.assertFalse(series.registrationOpen)
        return series

    def test_closed_event_rejected_in_cart(self):
        series = self._closed_series()
        response = self._cart_post([
            {'item_type': 'Event', 'item_id': series.id,
             'sku': f'EVENT_{series.id}_GENERAL', 'quantity': 1}
        ])
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            self.client.get(reverse('cart')).json().get('items', []), []
        )

    def test_closed_event_accepted_with_override_permission(self):
        series = self._closed_series()
        self.client.force_login(self.superuser)
        response = self._cart_post([
            {'item_type': 'Event', 'item_id': series.id,
             'sku': f'EVENT_{series.id}_GENERAL', 'quantity': 1}
        ])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json().get('items', [])), 1)

    # --- Door permissions ---

    def test_door_registration_rejected_without_permission(self):
        self.client.force_login(self.nonStaffUser)
        response = self.client.post(
            reverse('cart'),
            data=json.dumps({
                'items': [{'item_type': 'Event', 'item_id': self.series.id,
                           'sku': self._general_sku(), 'quantity': 1}],
                'checkout': False,
                'payAtDoor': True,
            }),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 403)


class CartSummaryViewTest(DefaultSchoolTestCase):
    '''
    Tests for CartSummaryView (/cart/summary/).  These tests cover the basic
    page rendering and the item-removal POST action.  Discount and voucher
    preview behaviour is tested in the discounts and vouchers apps respectively.
    '''

    def _set_session_cart(self, items, discount_code=None, payAtDoor=False):
        '''Helper: write a cart directly into the test session.'''
        cart = {'items': items, 'payAtDoor': payAtDoor}
        if discount_code:
            cart['discount_code'] = discount_code
        session = self.client.session
        session[REG_VALIDATION_STR] = {'cart': cart, 'payAtDoor': payAtDoor}
        session.save()

    def test_empty_cart_renders(self):
        '''CartSummaryView renders even when the session cart is empty.'''
        self._set_session_cart([])
        response = self.client.get(reverse('cartSummary'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context_data['cart_items'], [])
        self.assertEqual(response.context_data['gross_total'], 0)

    def test_event_item_shown_in_summary(self):
        '''An event added to the session cart appears in cart_items with the expected fields.'''
        series = self.create_series()
        sku = f'EVENT_{series.id}_GENERAL'
        self._set_session_cart([
            {'item_type': 'Event', 'item_id': series.id, 'sku': sku, 'quantity': 1}
        ])

        response = self.client.get(reverse('cartSummary'))

        self.assertEqual(response.status_code, 200)
        cart_items = response.context_data['cart_items']
        self.assertEqual(len(cart_items), 1)
        item = cart_items[0]
        self.assertEqual(item['item_id'], series.id)
        self.assertEqual(item['event'], series)
        self.assertAlmostEqual(item['price'], series.getBasePrice(payAtDoor=False))
        self.assertFalse(item['is_dropin'])
        # No _ROLE_ in sku, so role should not be set
        self.assertNotIn('role', item)

    def test_multiple_items_shown(self):
        '''Multiple events in the session cart each appear in cart_items.'''
        s1 = self.create_series()
        s2 = self.create_series(classDescription=self.levelTwoClassDescription)
        self._set_session_cart([
            {'item_type': 'Event', 'item_id': s1.id, 'sku': f'EVENT_{s1.id}_GENERAL', 'quantity': 1},
            {'item_type': 'Event', 'item_id': s2.id, 'sku': f'EVENT_{s2.id}_GENERAL', 'quantity': 1},
        ])

        response = self.client.get(reverse('cartSummary'))

        self.assertEqual(response.status_code, 200)
        cart_items = response.context_data['cart_items']
        self.assertEqual(len(cart_items), 2)
        item_ids = {item['item_id'] for item in cart_items}
        self.assertEqual(item_ids, {s1.id, s2.id})

    def test_gross_total_reflects_item_prices(self):
        '''gross_total in context equals sum of (price × quantity) across all items.'''
        series = self.create_series()
        self._set_session_cart([
            {'item_type': 'Event', 'item_id': series.id,
             'sku': f'EVENT_{series.id}_GENERAL', 'quantity': 2}
        ])

        response = self.client.get(reverse('cartSummary'))

        expected = series.getBasePrice(payAtDoor=False) * 2
        self.assertAlmostEqual(response.context_data['gross_total'], expected)

    def test_remove_item_updates_session(self):
        '''POSTing action=remove removes the targeted item from the session cart.'''
        series = self.create_series()
        sku = f'EVENT_{series.id}_GENERAL'
        self._set_session_cart([
            {'item_type': 'Event', 'item_id': series.id, 'sku': sku, 'quantity': 1}
        ])

        response = self.client.post(
            reverse('cartSummary'),
            data={'action': 'remove', 'item_id': str(series.id)},
        )

        self.assertRedirects(response, reverse('cartSummary'), fetch_redirect_response=False)
        updated_items = self.client.session[REG_VALIDATION_STR]['cart']['items']
        self.assertEqual(updated_items, [])

    def test_remove_one_of_two_items(self):
        '''Removing one item leaves the other intact in the session.'''
        s1 = self.create_series()
        s2 = self.create_series(classDescription=self.levelTwoClassDescription)
        self._set_session_cart([
            {'item_type': 'Event', 'item_id': s1.id, 'sku': f'EVENT_{s1.id}_GENERAL', 'quantity': 1},
            {'item_type': 'Event', 'item_id': s2.id, 'sku': f'EVENT_{s2.id}_GENERAL', 'quantity': 1},
        ])

        self.client.post(
            reverse('cartSummary'),
            data={'action': 'remove', 'item_id': str(s1.id)},
        )

        remaining = self.client.session[REG_VALIDATION_STR]['cart']['items']
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]['item_id'], s2.id)

    def test_unknown_action_is_safe(self):
        '''An unrecognised POST action redirects back without modifying the cart.'''
        series = self.create_series()
        sku = f'EVENT_{series.id}_GENERAL'
        self._set_session_cart([
            {'item_type': 'Event', 'item_id': series.id, 'sku': sku, 'quantity': 1}
        ])

        response = self.client.post(
            reverse('cartSummary'),
            data={'action': 'bogus'},
        )

        self.assertRedirects(response, reverse('cartSummary'), fetch_redirect_response=False)
        items = self.client.session[REG_VALIDATION_STR]['cart']['items']
        self.assertEqual(len(items), 1)

    # --- action=add tests ---------------------------------------------------

    def test_add_item_to_empty_cart(self):
        '''POSTing action=add to an empty session creates the cart and adds the item.'''
        series = self.create_series()
        sku = f'EVENT_{series.id}_GENERAL'

        response = self.client.post(reverse('cartSummary'), data={
            'action': 'add',
            'item_id': str(series.id),
            'sku': sku,
            'quantity': '1',
        })

        self.assertRedirects(response, reverse('cartSummary'), fetch_redirect_response=False)
        items = self.client.session[REG_VALIDATION_STR]['cart']['items']
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['item_id'], series.id)
        self.assertEqual(items[0]['sku'], sku)
        self.assertEqual(items[0]['quantity'], 1)
        self.assertEqual(items[0]['item_type'], 'Event')

    def test_add_item_to_existing_cart(self):
        '''POSTing action=add appends to a cart that already contains items.'''
        s1 = self.create_series()
        s2 = self.create_series(classDescription=self.levelTwoClassDescription)
        self._set_session_cart([
            {'item_type': 'Event', 'item_id': s1.id,
             'sku': f'EVENT_{s1.id}_GENERAL', 'quantity': 1},
        ])

        self.client.post(reverse('cartSummary'), data={
            'action': 'add',
            'item_id': str(s2.id),
            'sku': f'EVENT_{s2.id}_GENERAL',
            'quantity': '1',
        })

        items = self.client.session[REG_VALIDATION_STR]['cart']['items']
        self.assertEqual(len(items), 2)
        item_ids = {i['item_id'] for i in items}
        self.assertEqual(item_ids, {s1.id, s2.id})

    def test_add_item_with_role(self):
        '''action=add stores the role-bearing SKU and item_type correctly.'''
        series = self.create_series()
        lead_role = self.defaultDanceRoles.get(name='Lead')
        sku = f'EVENT_{series.id}_ROLE_{lead_role.id}'

        self.client.post(reverse('cartSummary'), data={
            'action': 'add',
            'item_id': str(series.id),
            'sku': sku,
            'quantity': '1',
        })

        items = self.client.session[REG_VALIDATION_STR]['cart']['items']
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['sku'], sku)

    def test_add_dropin_item(self):
        '''action=add with dropIn=true stores the dropIn and dropInOccurrence fields.'''
        series = self.create_series()
        occurrence = series.eventoccurrence_set.first()
        sku = f'EVENT_{series.id}_DROPIN_GENERAL'

        self.client.post(reverse('cartSummary'), data={
            'action': 'add',
            'item_id': str(series.id),
            'sku': sku,
            'quantity': '1',
            'dropIn': 'true',
            'dropInOccurrence': str(occurrence.id),
        })

        items = self.client.session[REG_VALIDATION_STR]['cart']['items']
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0].get('dropIn'))
        self.assertEqual(items[0].get('dropInOccurrence'), occurrence.id)

    def test_add_item_missing_id_shows_error(self):
        '''action=add with no item_id redirects back without modifying the cart.'''
        self._set_session_cart([])

        response = self.client.post(reverse('cartSummary'), data={
            'action': 'add',
            'item_id': 'notanumber',
            'sku': 'EVENT_0_GENERAL',
        })

        self.assertRedirects(response, reverse('cartSummary'), fetch_redirect_response=False)
        items = self.client.session[REG_VALIDATION_STR]['cart']['items']
        self.assertEqual(items, [])

    def test_add_item_falls_back_to_general_sku(self):
        '''action=add with no sku posted defaults to EVENT_{id}_GENERAL.'''
        series = self.create_series()

        self.client.post(reverse('cartSummary'), data={
            'action': 'add',
            'item_id': str(series.id),
            'quantity': '1',
        })

        items = self.client.session[REG_VALIDATION_STR]['cart']['items']
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['sku'], f'EVENT_{series.id}_GENERAL')


class BackButtonAdjustmentsResetTest(DefaultSchoolTestCase):
    '''
    Reproduces a bug in Invoice.updateTotals where the back-button reset
    path (invoices.py:416-432) restores each item's `adjustments` from
    `data._initial_adjustments`, defaulting to 0 when that key is absent.
    The key is never captured anywhere on the original pass, so any
    pre-existing non-discount adjustment is silently wiped to 0 on retry.
    '''

    def test_back_button_preserves_prior_non_discount_adjustments(self):
        series = self.create_series(pricingTier=self.defaultPricing)
        invoice = Invoice.objects.create(
            firstName='Back', lastName='Button', email='back@test.com',
            grossTotal=series.getBasePrice(),
            total=series.getBasePrice(),
            status=Invoice.PaymentStatus.preliminary,
        )
        item = InvoiceItem.objects.create(
            invoice=invoice,
            grossTotal=series.getBasePrice(),
            total=series.getBasePrice(),
            adjustments=-3,
            data={'_initial_total': series.getBasePrice()},
        )
        invoice.adjustments = -3
        invoice.data['saved_adjustments'] = True
        invoice.save()

        # Simulate the back-button retry path: updateTotals runs again on
        # the still-preliminary invoice, sees saved_adjustments=True, and
        # resets per-item totals/adjustments before re-applying anything.
        invoice.updateTotals(save=True, resetAdjustments=True)

        item.refresh_from_db()
        self.assertEqual(
            item.adjustments, -3,
            msg=(
                'Prior non-discount adjustment of -3 was wiped to {0} '
                'because _initial_adjustments was never captured.'
            ).format(item.adjustments),
        )

    def test_adjustment_saved_later_is_kept(self):
        '''
        An adjustment that is saved after the item was created (e.g. by staff
        in the admin) is kept on a reset.  If the item already had a temporary
        adjustment (e.g. from a post-tax voucher), only the change is kept.
        '''
        series = self.create_series(pricingTier=self.defaultPricing)
        price = series.getBasePrice()
        invoice = Invoice.objects.create(
            firstName='Back', lastName='Button', email='back@test.com',
            status=Invoice.PaymentStatus.preliminary,
        )
        item = InvoiceItem.objects.create(
            invoice=invoice, grossTotal=price, total=price,
            data={'_initial_total': price},
        )

        # A temporary adjustment, made the same way as updateTotals() makes
        # them (with a queryset update, not by saving the item).
        InvoiceItem.objects.filter(id=item.id).update(adjustments=-5)

        # Staff increase it by 3, as they would in the admin.
        item = InvoiceItem.objects.get(id=item.id)
        item.adjustments = -8
        item.save(updateInvoiceTotals=False)
        self.assertEqual(item.data['_persistent_adjustments'], -3)

        # Saving it again without a change records nothing more.
        item = InvoiceItem.objects.get(id=item.id)
        item.save(updateInvoiceTotals=False)
        self.assertEqual(item.data['_persistent_adjustments'], -3)

        invoice.refresh_from_db()
        invoice.data['saved_adjustments'] = True
        invoice.save()
        invoice.updateTotals(save=True, resetAdjustments=True)

        item.refresh_from_db()
        invoice.refresh_from_db()
        self.assertEqual(item.adjustments, -3)
        self.assertEqual(item.total, price)
        self.assertEqual(invoice.adjustments, -3)
