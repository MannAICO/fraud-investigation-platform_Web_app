# Goods Not Received and Wrong Amounts (Synthetic Policy)

## INR-1 Item not received
INR-1.1: A customer may dispute a purchase when the goods or services were never delivered.
INR-1.2: The customer must wait at least 15 days after the transaction date before disputing. Earlier claims receive REQUEST_INFO.
INR-1.3: The customer must have contacted the merchant first. If they have, and 15 or more days have passed, the outcome is MERCHANT_DISPUTE.
INR-1.4: If the customer has not contacted the merchant, the investigator must request proof of contact with the merchant.

## AMT-1 Wrong amount charged
AMT-1.1: A customer may dispute a charge that is higher than the agreed price.
AMT-1.2: If the customer states the amount they expected to pay and it is lower than the amount charged, the outcome is MERCHANT_DISPUTE for the difference.
AMT-1.3: If the expected amount is not stated, the investigator must request a receipt or quote.
